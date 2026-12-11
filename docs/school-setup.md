# Showing your school's events and news

The School tab copies two things from a school's website:

- its **calendar feed**, a standard `.ics` address, and
- optionally its **news page**.

Both are typed into the app and stored in its database. Nothing about your
school goes into this repository.

## 1. Find the addresses

- **Calendar:** on the school's calendar page, look for *Subscribe*, *iCal* or
  *Add to your calendar*. Copy the address that ends in `.ics` (an address
  starting `webcal://` works too).
- **News:** open the school's latest-news page and copy its address.

News has no standard format. The diary understands the layout used by one
common school website system. If yours is different, Settings will say the
news page can't be read; leave that box empty and the calendar still works.

## 2. Enter them

Open **Settings > School**, paste the addresses, press **Save**, then
**Sync now**.

## 3. Switch on the timer

As root on the server, so it refreshes every 6 hours:

```bash
cp /opt/diary-app/deploy/diary-school.service /opt/diary-app/deploy/diary-school.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now diary-school.timer
systemctl list-timers diary-school.timer
journalctl -u diary-school -n 20 --no-pager     # what the last sync said
```

## What you see

- **Coming up:** every event from today onwards, grouped by month.
- **Latest news:** the ten newest posts. Tap one to read it in the app.
- Posts that are just a PDF, and links inside posts, can be opened from a
  phone. The kitchen iPad is locked to the diary, so it only names them.
  The diary never downloads attachments.

## Adding events to your calendar

This needs the [Outlook calendar](outlook-setup.md) connected, with the
permission to write to it (see *Upgrading from the read-only version* there).

Press **Add** beside an event, choose who it is for, then **Add to calendar**.
It goes into Outlook as `Name : what`, on the calendar you ticked in
**Settings > Calendar** (if you ticked more than one, choose which in
**Settings > School**).

- All-day events stay all-day. A time with no end lasts an hour.
- The school's page about the event, if it has one, goes in the notes.
- The row then says **Added ✓**. If you delete it in Outlook, open the row and
  press **Add it again**.
- An event further ahead than your synced weeks is in Outlook straight away,
  and shows on the diary's Calendar tab once it is within them.
- If the school later moves or cancels it, change your calendar in Outlook:
  the diary does not edit or delete events.

## If something is wrong

| Message | What to do |
| --- | --- |
| "That address isn't a calendar feed." | You probably pasted the calendar *web page*. Find the `.ics` address. |
| "The news page isn't laid out in a way the diary can read." | The site is a different system, or was redesigned. The last copy stays. |
| "That site's robots.txt asks automated tools not to read this page." | The school does not allow it; leave that box empty. |
| "The site answered with an error" / "took too long" | The last good copy still shows. It tries again in 6 hours, or press **Sync now**. |
