# CRM webhook bridge

Talkies can attach exact CRM record IDs to a saved meeting. It does not search your CRM or guess matches. Set up a generic webhook destination in Settings for your Zapier, Make, n8n or custom automation, then attach the IDs from your CRM:

```sh
talkies crm 123 --deal DEAL-42 --contact CONTACT-9 --company COMPANY-2
```

The number is the Talkies meeting ID shown in history. Each call replaces all three associations, so include every ID you want to keep. `talkies crm 123 --clear` removes the associations. These operations require Talkies to be running and do not send anything.

Inspect the exact payload for your existing webhook destination before sending:

```sh
talkies crm 123 --preview DESTINATION-ID
talkies crm 123 --preview DESTINATION-ID --transcript
```

Destination IDs are present in the existing destination settings API. The preview contains the masked destination address, selected meeting content and the fingerprint checked by the existing Send button. Preview does not send. The default selects notes; `--transcript` adds the transcript. Private meetings remain blocked. Actual delivery uses the existing Share → Send flow and its privacy settings, outbound record and stale-preview protection.

Only associated meetings add these fields to generic webhook JSON:

```json
{
  "crm": {"deal_id": "DEAL-42", "contact_id": "CONTACT-9", "company_id": "COMPANY-2"},
  "sync": {"key": "talkies-a-stable-meeting-key", "revision": "content-sha256"}
}
```

Configure the receiver to upsert one meeting activity by `sync.key`, attach it to the supplied CRM record IDs and replace its notes on later deliveries. Deduplicate an unchanged payload by the pair of `sync.key` and `sync.revision`. The key survives re-association and clearing/re-attaching IDs. The revision is an opaque content hash, not a sequence number; content or chosen parts changing produces a different revision. Your receiver must implement upsert and ordering itself. Sending to a catch hook that always creates an activity can still create duplicates.

No CRM credentials or provider-specific connection are added. IDs are stored with the meeting and included in its generic webhook preview and payload. Existing Slack and Notion formats remain unchanged. Clearing the links does not delete or detach anything already received by your CRM. Backups or copies of an associated meeting preserve its key, so receivers should scope keys to the same Talkies workspace.
