# Public suggestions to a source list

A reader of a report or site can tell us about a local newsroom missing from a
dataset's source list, or one we have wrong, through a public link:

    https://datadesk.localnewsimpact.org/suggest/<uuid>/

Each link is made for **one dataset** and **one page** (Review → Publisher
records → *Public suggestion links*, `/review/suggestion-forms/`). Anyone who
may write the dataset can make a link or switch one off. Making, switching on
and switching off are audited (`suggestion_form:*`).

## What the reader sees

Each link sets its own **headline**, **introduction** and **thanks** (Wording,
on the manage page; changes are audited as `suggestion_form:wording`). Left
empty, each is the default: "Suggest a newsroom for {dataset}", a two-line
introduction, and a thank-you saying a reviewer reads every suggestion.

Opened from anywhere but its page, the form is still shown, greyed out, with
a link to the page it is sent from, so a reader who was sent the address sees
what it asks and where to go. It cannot be sent from there.

## Where a suggestion goes

The public form writes nothing to `sources`. A submission becomes
`ChangeProposal` rows (`origin = "public"`, the link's dataset), in the same
queue as the signed-in "propose a change" and "report a publisher" forms:

| The website given | Becomes |
| --- | --- |
| Not a source anywhere | A new publisher: one row per field given, grouped by the submission; accepting creates the source |
| A source in this dataset | A correction: one row per field (name, street address, city, county, owner, newsroom type, publication frequency) that differs from the record; with none, one report row carrying what the reader said should change |
| A source in another dataset only | One report row on that record, saying which dataset it was suggested for |

## What the form asks

Website (required), newsroom name, street address, city, county, state, owner,
newsroom type, publication frequency, an ownership event and its year, what
should change, and how the reader knows.

- **Street address** and **publication frequency** are the schema's
  `meta.address1` and `meta.frequency` (`datasets/schema.py`), held to the
  schema's own rules: a number and a street; one of the frequencies the corpus
  has a single spelling for (daily, weekly, monthly, continuous).
- **Ownership event** is one of sold, merged, closed, launched, renamed, with
  an optional four-digit year. The form records no `outlet_event`: the event is
  the first line of the submission's detail ("Ownership event: Sold, 2024."),
  and the reviewer records it with its evidence (docs/OUTLET_EVENTS.md). On a
  listed newsroom an event alone is enough to send.

The website is matched by host, with or without `www.`. The reader's name and
email are required, kept on the rows (`submitter_name`, `submitter_email`) and
shown to reviewers only, as "Reported by …, on the public suggestion form".
How they know (`citation`) is required, as of a signed-in proposal.

## What keeps a public form from being stuffed

Each check turns away a different kind of traffic, and none is enough alone.

1. **The referring page.** The form opens only when the browser's Referer is
   the link's page. Another site's page sends only its origin by default, so
   the path is compared when it is sent and not required when it is not; to
   send it, link or frame with `referrerpolicy="no-referrer-when-downgrade"`.
   The response's `Content-Security-Policy: frame-ancestors <page>` lets only
   that page frame the form.
   A link printed in a PDF or scanned from a QR code arrives with no Referer.
   A link marked **Opens directly** (`direct_visits`, set when the link is
   made or switched on its row, audited) skips this check for page views;
   checks 2 to 5 and the frame-ancestors header still apply.
2. **A signed ticket** from that page view, which a post must carry back,
   no sooner than 3 seconds and no later than 2 hours after. It is also what
   stands in for the CSRF cookie, which a browser does not send to a form
   framed on another site.
3. **A hidden field** no person sees. A post that fills it is told "thank
   you" and dropped.
4. **Cloudflare Turnstile**, verified on the server with the reader's
   address. With `TURNSTILE_SITE_KEY` or `TURNSTILE_SECRET_KEY` unset, every
   link refuses every submission.
5. **Daily caps**: per link (default 50 a day) and per address (default 5),
   counted from `SuggestionReceipt` rows. The address is kept only as a keyed
   hash.

## Configuration

The Cloudflare Turnstile widget is "datadesk public suggestions", managed
mode, hostname `datadesk.localnewsimpact.org`. Both values are set by the
deploy (`gcp/cloudbuild/cloudbuild-datadesk.yaml`), which replaces the
service's environment on every run, so neither is set by hand:

- `TURNSTILE_SITE_KEY`: the widget's site key, the `_TURNSTILE_SITE_KEY`
  substitution. Public: every page with the widget carries it.
- `TURNSTILE_SECRET_KEY`: Secret Manager `turnstile-secret-key` in
  `lnic-datadesk`.
