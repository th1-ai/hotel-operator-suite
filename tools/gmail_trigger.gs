/**
 * Gmail Email Trigger
 *
 * Pings the Supabase Edge Function to check each inbox for new emails.
 * The Edge Function handles fetching, parsing, and storing.
 *
 * Templatized for the hotel-operator-suite. Configure via Apps Script properties:
 *   File → Project Settings → Script Properties, add:
 *     EDGE_FUNCTION_URL — your Supabase functions/v1/email-receiver URL
 *     SECRET            — value of WEBHOOK_SECRET from your .env
 *     ANON_KEY          — your Supabase anon key
 *     INBOX_PRIMARY     — primary inbox address
 *     INBOX_BOOKINGS    — bookings inbox address
 *     INBOX_RENTALS     — rentals inbox address
 *
 * Setup:
 *   1. Paste into script.google.com → New Project
 *   2. Add the script properties above
 *   3. Run setup() once to create the time-driven trigger
 *   4. Done — runs every minute automatically
 */

const PROPS = PropertiesService.getScriptProperties();
const EDGE_FUNCTION_URL = PROPS.getProperty("EDGE_FUNCTION_URL");
const SECRET = PROPS.getProperty("SECRET"); // WEBHOOK_SECRET_PLACEHOLDER — set this to the value of WEBHOOK_SECRET from your `.env`
const ANON_KEY = PROPS.getProperty("ANON_KEY");

const ACCOUNTS = [
  PROPS.getProperty("INBOX_PRIMARY"),
  PROPS.getProperty("INBOX_BOOKINGS"),
  PROPS.getProperty("INBOX_RENTALS"),
].filter(Boolean);

/**
 * Main function — called by the time-driven trigger.
 * Sends a Pub/Sub-formatted POST for each account.
 */
function checkEmails() {
  for (const email of ACCOUNTS) {
    const payload = {
      message: {
        data: Utilities.base64Encode(JSON.stringify({
          emailAddress: email,
          historyId: "0",  // Edge Function uses stored historyId, not this value
        })),
      },
    };

    try {
      const resp = UrlFetchApp.fetch(EDGE_FUNCTION_URL + "?secret=" + SECRET, {
        method: "post",
        contentType: "application/json",
        headers: {
          "Authorization": "Bearer " + ANON_KEY,
        },
        payload: JSON.stringify(payload),
        muteHttpExceptions: true,
      });
      Logger.log(email + ": " + resp.getResponseCode() + " " + resp.getContentText());
    } catch (e) {
      Logger.log(email + ": ERROR " + e.message);
    }
  }
}

/**
 * Run this once to create the time-driven trigger (every 1 minute).
 */
function setup() {
  // Remove existing triggers to avoid duplicates
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));

  ScriptApp.newTrigger("checkEmails")
    .timeBased()
    .everyMinutes(1)
    .create();

  Logger.log("Trigger created: checkEmails runs every 1 minute.");
}

/**
 * Run this to remove all triggers (stops the polling).
 */
function teardown() {
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  Logger.log("All triggers removed.");
}
