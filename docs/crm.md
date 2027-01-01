# CRM webhook bridge

Talkies can attach exact CRM record IDs to a saved meeting. It does not search your CRM or guess matches. Set up a generic webhook destination in Settings for your Zapier, Make, n8n or custom automation, then attach the IDs from your CRM:

```sh
talkies crm 123 --deal DEAL-42 --contact CONTACT-9 --company COMPANY-2
```

The number is the meeting's own. It stands under the meeting's title in the window, where pressing it copies it, and in `talkies history --mode meeting`. Each call replaces all three associations, so include every ID you want to keep. `talkies crm 123` alone shows what is attached, and `talkies crm 123 --clear` removes it, from a private meeting too. These operations require Talkies to be running and do not send anything.

The window does the same. With the meeting open, press ⌘K (Ctrl+K on Linux) and type “CRM”, or choose **Add its CRM IDs** when you are about to send it to a webhook. The IDs then stand on the meeting's page, to change or remove.

Inspect the exact payload for your existing webhook destination before sending, by the name you gave it in Settings:

```sh
talkies crm 123 --preview "My CRM"
talkies crm 123 --preview "My CRM" --transcript
```

With a name it doesn't know, the command lists those there are. The preview contains the masked destination address, selected meeting content and the fingerprint checked when you press Send. Preview does not send. It shows what **Share › Send to** sends when you change nothing in Share: the write-up as others read it, without your own notes. `--transcript` adds the transcript, as choosing Transcript in Share does. A destination that sends by itself after a write-up you ask for (never after notes written automatically) gets the write-up as you see it instead, with your own notes from the meeting as `my_notes`. Private meetings remain blocked. Actual delivery uses the existing Share › Send to flow and its privacy settings, outbound record and stale-preview protection.

Only associated meetings add these fields to generic webhook JSON:

```json
{
  "crm": {"deal_id": "DEAL-42", "contact_id": "CONTACT-9", "company_id": "COMPANY-2"},
  "sync": {"key": "talkies-a-stable-meeting-key", "revision": "content-sha256"}
}
```

Configure the receiver to upsert one meeting activity by `sync.key`, attach it to the supplied CRM record IDs and replace its notes on later deliveries. Deduplicate an unchanged payload by the pair of `sync.key` and `sync.revision`. The key survives re-association and clearing/re-attaching IDs. The revision is an opaque content hash, not a sequence number; content or chosen parts changing produces a different revision. Your receiver must implement upsert and ordering itself. Sending to a catch hook that always creates an activity can still create duplicates.

No CRM credentials or provider-specific connection are added. IDs are stored with the meeting and included in its generic webhook preview and payload. Existing Slack and Notion formats remain unchanged. Clearing the links does not delete or detach anything already received by your CRM. Backups or copies of an associated meeting preserve its key, so receivers should scope keys to the same Talkies workspace.
