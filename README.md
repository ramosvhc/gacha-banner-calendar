# Banner Atlas

Banner Atlas displays limited character banners for Genshin Impact, Neverness to Everness, and Zenless Zone Zero. The three timeline tracks show each banner's first and last calendar day. The page also shows which banners are live and which are announced.

## Host on GitHub Pages

1. Push the contents of this directory to the default branch of a GitHub repository. Include the hidden `.github` directory. GitHub Pages on GitHub Free uses a public repository.
2. In **Settings → Pages**, set **Source** to **GitHub Actions**.
3. In **Actions → Refresh banner calendar**, run the workflow from the default branch. Its **Publish refreshed calendar and feed** step reports the site URL.
4. Open the site. Use **Subscribe to calendar** to copy its `banners.ics` URL.

The workflow fetches the schedule at 06:17, 12:17, and 18:17 UTC. It saves the refreshed schedule to the repository and deploys the timeline and feed together in the same run. While open, the hosted page fetches published data every 20 minutes. GitHub can delay scheduled runs.

If a source fails, the workflow reports the failure and retains saved dates. Zenless can still refresh from its other source, and the timeline indicates a partial check. If every game check fails, the workflow fails and the last published version remains available.

## Use the subscription

Add the published feed by URL in Google Calendar (**Other calendars → From URL**), Apple Calendar (**File → New Calendar Subscription**), or Outlook (**Add calendar → Subscribe from web**). The calendar app controls how often it retrieves the published feed. Importing the file creates a one-time copy.

## Open or update locally

Open `index.html` to view the data saved in this folder. The local page's **Refresh** button reloads that snapshot. To regenerate the local data with Python 3.12 or newer, run:

```sh
python -m pip install "requests>=2.32,<3" "beautifulsoup4>=4.12,<5" tzdata
python scripts/sync_banners.py
```

The updater uses the public GAGETHER schedules and also checks Prydwen for Zenless Zone Zero. It adds banners once a source publishes both dates. The Zenless importer reads Prydwen's EU schedule and skips teasers without confirmed date ranges. The timeline and subscription use all-day dates. Opening and closing times depend on the game server. For NTE, the updater converts a published end time with a time zone to the Paris date when the card provides one. It uses the source's displayed day otherwise. [GAGETHER](https://gagether.wiki/en) · [Prydwen](https://www.prydwen.gg/zenless/banners)
