"""
Cloudbeds API Client
Handles OAuth2 authentication and provides methods for common API endpoints.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    from cloudbeds_api import CloudbedsAPI
    api = CloudbedsAPI()
    properties = api.get_properties()
"""

import os
import sys
import time
import threading
from collections import deque

import requests
from dotenv import load_dotenv

load_dotenv()

# Cloudbeds rate limit: max 4 API calls per second.
# Enforced globally across all CloudbedsAPI instances.
MAX_CALLS_PER_SECOND = 4


class _RateLimiter:
    """Thread-safe sliding-window rate limiter."""

    def __init__(self, max_calls, period=1.0):
        self._max_calls = max_calls
        self._period = period
        self._timestamps = deque()
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            now = time.monotonic()
            # Remove timestamps older than the window
            while self._timestamps and now - self._timestamps[0] >= self._period:
                self._timestamps.popleft()
            if len(self._timestamps) >= self._max_calls:
                sleep_until = self._timestamps[0] + self._period
                sleep_time = sleep_until - now
                if sleep_time > 0:
                    time.sleep(sleep_time)
            self._timestamps.append(time.monotonic())


_rate_limiter = _RateLimiter(MAX_CALLS_PER_SECOND)


class CloudbedsAPI:
    def __init__(self):
        cb_host = os.getenv("CLOUDBEDS_HOST", "hotels.cloudbeds.com")
        self.base_url = os.getenv("CLOUDBEDS_API_BASE_URL", f"https://{cb_host}/api/v1.2/")
        self._cb_host = cb_host
        self.access_token = os.getenv("CLOUDBEDS_ACCESS_TOKEN")
        self.api_key = os.getenv("CLOUDBEDS_API_KEY")
        self.refresh_token = os.getenv("CLOUDBEDS_REFRESH_TOKEN")
        self.client_id = os.getenv("CLOUDBEDS_CLIENT_ID")
        self.client_secret = os.getenv("CLOUDBEDS_CLIENT_SECRET")

        self._env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
        self._token_url = f"https://{cb_host}/api/v1.2/access_token"

        # Use access_token if available, otherwise fall back to API key
        self.token = self.access_token or self.api_key
        if not self.token:
            print("Error: No authentication configured.")
            print("Set CLOUDBEDS_ACCESS_TOKEN or CLOUDBEDS_API_KEY in .env")
            sys.exit(1)

    def _headers(self):
        return {"Authorization": f"Bearer {self.token}"}

    def _refresh_access_token(self):
        """Use the refresh token to get a new access token and save it to .env."""
        if not self.refresh_token or not self.client_id or not self.client_secret:
            return False
        try:
            response = requests.post(self._token_url, data={
                "grant_type": "refresh_token",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
            })
            if response.status_code != 200:
                return False
            data = response.json()
            self.token = data["access_token"]
            self.access_token = data["access_token"]
            if data.get("refresh_token"):
                self.refresh_token = data["refresh_token"]
            # Save to .env so future runs don't need to refresh
            try:
                from dotenv import set_key
                env_path = os.path.abspath(self._env_path)
                set_key(env_path, "CLOUDBEDS_ACCESS_TOKEN", self.token)
                if data.get("refresh_token"):
                    set_key(env_path, "CLOUDBEDS_REFRESH_TOKEN", self.refresh_token)
            except Exception:
                pass  # Non-fatal — token still works in memory
            return True
        except Exception:
            return False

    def _request(self, method, url, **kwargs):
        """Make a request with auto-refresh on 401."""
        response = method(url, headers=self._headers(), **kwargs)
        if response.status_code == 401 and self._refresh_access_token():
            response = method(url, headers=self._headers(), **kwargs)
        response.raise_for_status()
        return response.json()

    def _get(self, endpoint, params=None):
        """Make authenticated GET request to the Cloudbeds API."""
        _rate_limiter.wait()
        url = f"{self.base_url.rstrip('/')}/{endpoint}"
        return self._request(requests.get, url, params=params)

    def _post(self, endpoint, data=None):
        """Make authenticated POST request to the Cloudbeds API."""
        _rate_limiter.wait()
        url = f"{self.base_url.rstrip('/')}/{endpoint}"
        return self._request(requests.post, url, data=data)

    def get_properties(self):
        """Get all properties (hotels) accessible with current credentials."""
        return self._get("getHotels")

    def get_reservations(self, property_id, **kwargs):
        """Get reservations for a property."""
        params = {"propertyID": property_id, **kwargs}
        return self._get("getReservations", params)

    def get_guests(self, property_id, **kwargs):
        """Get guests for a property."""
        params = {"propertyID": property_id, **kwargs}
        return self._get("getGuests", params)

    def get_rooms(self, property_id):
        """Get rooms for a property."""
        return self._get("getRooms", params={"propertyID": property_id})

    def get_reservation(self, reservation_id, property_id):
        """Get a single reservation by ID."""
        return self._get("getReservation", params={
            "reservationID": reservation_id,
            "propertyID": property_id,
        })

    def get_guest(self, guest_id, property_id):
        """Get a single guest by ID."""
        return self._get("getGuest", params={
            "guestID": guest_id,
            "propertyID": property_id,
        })

    def get_housekeeping(self, property_id):
        """Get housekeeping status for all rooms."""
        return self._get("getHousekeepingStatus", params={
            "propertyID": property_id,
        })

    def get_rate_plans(self, property_id, start_date, end_date, detailed=False):
        """Get rate plans with availability for a date range.

        Set detailed=True to include the per-night roomRateDetailed array
        (rate, minLos, maxLos, closedToArrival, etc.) — needed to compare
        before issuing a patchRate.
        """
        params = {
            "propertyID": property_id,
            "startDate": start_date,
            "endDate": end_date,
        }
        if detailed:
            params["detailedRates"] = "true"
        return self._get("getRatePlans", params=params)

    def patch_rate(self, body):
        """Update rate and/or restrictions on one or more rate plans.

        body = {
            "rates": [
                {
                    "rateID": "<rateID from getRatePlans>",
                    "interval": [
                        {
                            "startDate": "YYYY-MM-DD",
                            "endDate": "YYYY-MM-DD",
                            "rate": <int|float>,            # optional — per-night EUR
                            "minLos": <int>,                # optional
                            "maxLos": <int>,                # optional
                            "closedToArrival": <bool>,      # optional
                            "closedToDeparture": <bool>,    # optional
                        },
                        ...
                    ]
                },
                ...
            ]
        }

        Notes:
        - Only non-derived (base) rates accept a 'rate' update. Derived rates
          accept restriction updates only.
        - Async: response returns a jobReferenceID. Poll getRateJobs to confirm.
        - Up to 30 intervals per call. Endpoint rate limit: 2500 req / 15 min.
        """
        _rate_limiter.wait()
        url = f"{self.base_url.rstrip('/')}/patchRate"
        return self._request(requests.post, url, json=body)

    # --- Webhook management (uses v1.3 API) ---

    def _v13_post(self, endpoint, data=None):
        """POST to Cloudbeds v1.3 API."""
        _rate_limiter.wait()
        url = f"https://{self._cb_host}/api/v1.3/{endpoint}"
        return self._request(requests.post, url, data=data)

    def _v13_get(self, endpoint, params=None):
        """GET from Cloudbeds v1.3 API."""
        _rate_limiter.wait()
        url = f"https://{self._cb_host}/api/v1.3/{endpoint}"
        return self._request(requests.get, url, params=params)

    def register_webhook(self, endpoint_url, obj, action):
        """Register a webhook subscription."""
        return self._v13_post("postWebhook", data={
            "endpointUrl": endpoint_url,
            "object": obj,
            "action": action,
        })

    def get_webhooks(self):
        """List all registered webhooks."""
        return self._v13_get("getWebhooks")

    def delete_webhook(self, webhook_id):
        """Delete a webhook subscription."""
        return self._v13_post("deleteWebhook", data={
            "webhookID": webhook_id,
        })

    # --- Reservation management ---

    def post_reservation_note(self, reservation_id, note, property_id):
        """Add a note to a reservation."""
        return self._post("postReservationNote", data={
            "reservationID": reservation_id,
            "propertyID": property_id,
            "reservationNote": note,
        })

    def post_item(self, reservation_id, property_id, item_id, quantity=1,
                  sub_reservation_id=None):
        """Add a pre-configured product/item charge to a reservation.

        Use getItems to find available item IDs first. Set the relevant item ID
        in your .env (e.g. PMS_UPGRADE_ITEM_ID) so callers can read it via
        os.getenv() rather than hardcoding values.

        Args:
            sub_reservation_id: Allocate the charge to a specific room.
                Use the subReservationID from get_reservation() assigned[] data.
                Required for proper room-level allocation (e.g. room upgrades).
        """
        data = {
            "reservationID": reservation_id,
            "propertyID": property_id,
            "itemID": item_id,
            "itemQuantity": quantity,
        }
        if sub_reservation_id:
            data["subReservationID"] = sub_reservation_id
        return self._post("postItem", data=data)

    def get_items(self, property_id):
        """Get available items/products that can be added to reservations."""
        return self._get("getItems", params={"propertyID": property_id})

    def change_room_type(self, reservation_id, property_id, new_room_type_id, new_room_id,
                         checkin_date, checkout_date, adults, children=0):
        """Change a reservation's room type (cross-type move).

        Uses putReservation with rooms array. Note: this resets the rate to
        the new room type's rack rate. Use post_adjustment() afterwards to
        correct the rate if needed.

        Args:
            new_room_type_id: Target room type ID. Look up via getRoomTypes.
            new_room_id: Target room instance ID.
                         Note: the PMS may assign a different room of the same type.
        """
        _rate_limiter.wait()
        url = f"{self.base_url.rstrip('/')}/putReservation"
        return self._request(requests.put, url, data={
            "reservationID": reservation_id,
            "propertyID": property_id,
            "rooms[0][roomTypeID]": new_room_type_id,
            "rooms[0][roomID]": new_room_id,
            "rooms[0][checkinDate]": checkin_date,
            "rooms[0][checkoutDate]": checkout_date,
            "rooms[0][adults]": str(adults),
            "rooms[0][children]": str(children),
        })

    def post_room_assign(self, reservation_id, property_id, old_room_id, new_room_id):
        """Move a reservation between rooms of the SAME room type.

        Uses v1.3 postRoomAssign. Only works within the same room type.
        For cross-type moves, use change_room_type().
        """
        _rate_limiter.wait()
        url = f"https://{self._cb_host}/api/v1.3/postRoomAssign"
        return self._request(requests.post, url, data={
            "reservationID": reservation_id,
            "propertyID": property_id,
            "oldRoomID": old_room_id,
            "newRoomID": new_room_id,
        })

    def post_adjustment(self, reservation_id, property_id, amount, adj_type="rate", notes=""):
        """Add a rate/product/fee/tax adjustment to a reservation.

        Positive amount = discount (reduces balance).
        Negative amount = surcharge (increases balance).
        Amount is split between base + VAT automatically by Cloudbeds.

        Args:
            adj_type: 'rate', 'product', 'fee', or 'tax'
        """
        return self._post("postAdjustment", data={
            "reservationID": reservation_id,
            "propertyID": property_id,
            "amount": str(amount),
            "type": adj_type,
            "notes": notes,
        })

    def post_reservation(self, property_id, start_date, end_date,
                         guest_first_name, guest_last_name, guest_country,
                         rooms, adults, children=None,
                         guest_email="", guest_zip="", guest_phone="",
                         payment_method="credit", source_id=None,
                         estimated_arrival_time=None,
                         send_email_confirmation=False):
        """Create a new reservation.

        Args:
            rooms: list of dicts with roomTypeID and quantity, e.g.
                   [{"roomTypeID": "123", "quantity": 1}]
            adults: list of int, one per room entry
            children: list of int, one per room entry (defaults to 0s)
            guest_country: 2-letter ISO code (e.g. 'GB', 'FR')
            payment_method: 'cash', 'credit', 'ebanking', 'pay_pal'
        """
        if children is None:
            children = [0] * len(rooms)
        data = {
            "propertyID": property_id,
            "startDate": start_date,
            "endDate": end_date,
            "guestFirstName": guest_first_name,
            "guestLastName": guest_last_name,
            "guestCountry": guest_country,
            "guestEmail": guest_email,
            "guestZip": guest_zip,
            "paymentMethod": payment_method,
        }
        if guest_phone:
            data["guestPhone"] = guest_phone
        if source_id:
            data["sourceID"] = source_id
        if estimated_arrival_time:
            data["estimatedArrivalTime"] = estimated_arrival_time
        data["sendEmailConfirmation"] = "1" if send_email_confirmation else "0"
        for i, room in enumerate(rooms):
            data[f"rooms[{i}][roomTypeID]"] = room["roomTypeID"]
            data[f"rooms[{i}][quantity]"] = str(room.get("quantity", 1))
            if room.get("ratePlanID"):
                data[f"rooms[{i}][ratePlanID]"] = room["ratePlanID"]
            data[f"adults[{i}][roomTypeID]"] = room["roomTypeID"]
            data[f"adults[{i}][quantity]"] = str(adults[i])
            data[f"children[{i}][roomTypeID]"] = room["roomTypeID"]
            data[f"children[{i}][quantity]"] = str(children[i])
        return self._post("postReservation", data=data)

    def post_payment(self, reservation_id, property_id, amount, payment_type="debit",
                     description=""):
        """Record a payment on a reservation.

        Args:
            payment_type: 'cash', 'credit', 'debit', 'check', 'bank_transfer', 'other'
        """
        return self._post("postPayment", data={
            "reservationID": reservation_id,
            "propertyID": property_id,
            "amount": str(amount),
            "type": payment_type,
            "description": description,
        })
