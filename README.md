# Event feeds

Reads event listings from venue websites and publishes them as RSS and iCal.
GitHub Actions runs it daily and publishes the result on GitHub Pages.

- `all.xml` / `all.ics`: every venue together
- `<id>.xml` / `<id>.ics`: one venue

Run it locally with `uv run feeds.py`; the output goes to `public/`.

## Adding a site

Add a `[[site]]` block to `sites.toml` and push. Every site needs `id`, `name`, `type` and `url`;
`location` is optional. Try the types in this order:

1. **`ical`**: the site has a calendar feed. Look for an "iCal" or "Add to calendar" link. On WordPress
   sites using The Events Calendar, try `/events/?ical=1`.
2. **`jsonld`**: the page source contains `application/ld+json` with an `Event` in it.
3. **`html`**: anything else with Dutch dates. Give CSS selectors:
   - `block`: the box around one event
   - `date`: inside it, the date text, such as "Zondag 10 januari, 15.00 uur" or "Iedere zondag, 10.00 tot 12.00 uur"
   - `title`: inside it, the title
   - `description`, `link`: optional
   - `link_text`: optional; only follow links whose text matches this pattern

Pages that only show their events after running JavaScript are not supported.

## Good to know

- Events without an end time are given two hours.
- If a site fails or suddenly lists nothing, its earlier events are kept and the workflow run is marked as failed.
- `state.json` remembers when each event was first seen, which is its date in the RSS feed.
