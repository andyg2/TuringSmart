# Source spec files

A **spec file** describes one source of readings completely, in data: what to ask
for, how to sign in, which parts of the answer become readings, what the settings
form asks for, and what the editor previews before the source is connected. Drop
one into a specs folder and the source appears in the editor's list of sources to
add, without a restart. Remove it and it goes.

The format is `turingsmart-source/1`. Its JSON Schema is
[`spec.schema.json`](spec.schema.json), generated from the model the editor
validates with (`app/backend/sensors/specs/model.py`), so an editor such as VS
Code can check and complete a spec as it is written. The design and the reasoning
behind it are in issue #4.

## Where specs live

| Folder | What is there |
|---|---|
| `specs/` in the program | The specs shipped with the editor. Checked in CI. |
| `Documents\TuringSmart\specs` | The person's own, installed from the settings page or dropped in. Running from source this is `my-specs/`, so it never mixes with the shipped ones. |

A spec in the person's folder replaces a shipped one with the same `id`. A spec
whose `id` is a built-in source's name is refused. A file that cannot be used is
listed on the settings page with the reason; it is never skipped silently.

An exported app has no specs folder. The builder writes each spec it needs into the
app's settings, so the app reads exactly the spec it was built with.

## A whole spec

```yaml
spec: turingsmart-source/1
id: pihole                      # the file is pihole.yaml
name: Pi-hole
category: Network / Ad blocking
aliases: [pi hole, dns blocker]
hint: Queries, how many were blocked and whether blocking is on.
settings:
  - {key: host, label: Address, placeholder: pi.hole, required: true}
  - {key: password, label: App password, secret: true}
auth:
  type: login
  request: {method: POST, url: "http://{host}/api/auth", json: {password: "{password}"}}
  token: session.sid
  send: {header: X-FTL-SID}
poll: {every: 30, at_least: 5}
requests:
  summary: {url: "http://{host}/api/stats/summary"}
  blocking: {url: "http://{host}/api/dns/blocking"}
probe: summary
readings:
  - {id: blocked_percent, from: summary, path: queries.percent_blocked, unit: "%",
     round: 1, sample: 14.2, moves: true}
  - {id: blocking, from: blocking, path: blocking, kind: word,
     map: {enabled: "on", disabled: "off"}, sample: "on"}
recorded:
  summary: {"queries": {"percent_blocked": 14.18}}
  blocking: {"blocking": "enabled"}
```

A panel binds these as `/pihole1/blocked_percent`: the spec's `prefix` (or its id
with the non-letters taken out), the source's number, and the reading's own `id`.

## The parts

**Catalogue entry:** `name`, `category`, `brand`, `aliases`, `region`, `hint`.
The settings page searches all of them. Every address the spec names itself is
added to the hint, so the person sees where it will connect before adding it.

**Settings** are the boxes in the form: `key`, `label`, `hint`, `placeholder`,
`default`, `required`, `type` (`text`, `number`, `select` with `options`) and
`secret`. A secret is locked to the Windows account when saved, exactly like a
token, and an exported app asks for it once when it cannot be unlocked.

**Requests** are named. Each has a `method`, a `url`, `query`, `headers`, and a body
given as `json`, `form`, or text in `body` with a `content_type` (for XML and SOAP).
A `url` is usually `http://{host}/...` for a device, or a fixed address for a service.
For a service that also comes as a server of your own, start it with a setting
instead, `"{url}/api/v3/checks/"`, and give that setting the public address as its
default: the person sees it filled in and can change it. `https://` is assumed when
they leave it off.
`parse` is `auto`, `json`, `xml` or `text`. `verify: false` accepts a certificate a
device made for itself, and only for an address the person types in. Requests run in
the order written, and a later one can use an earlier one's answer as
`{summary.queries.total}`. `optional: true` marks a request that can only be made
some of the time, because it refers to part of an earlier answer that is not always
there, such as the film a media server is playing. When it cannot be made or is
refused, its readings are absent and the rest of the source carries on. The same
holds when its answer is empty or cannot be read, and an optional request built on
a setting the person left empty is not sent at all. Use it freely for any endpoint
that some versions of a device lack. A setting and a request may share a name: written
bare in an address, the name means the setting.

**`probe`** names the request that must answer before the source is added. A source
in the list is one that answered.

**`poll`**: `every` is how often it is asked, the default for the cache-seconds box;
`at_least` is the floor the vendor's terms require, which the person cannot go below.

**Readings** pick values out of the answers:

| Field | Meaning |
|---|---|
| `id`, `name` | The reading's own name, which a panel binds, and its label. |
| `from` | Which request's answer. Defaults to the first. |
| `path` | `a.b`, `list[0]`, `list[-1]`, `items[name=CPU].value` (the first match), `list.#` (how many), `device[]` (a list, even of one, for XML). `checks[?status=down]` keeps every match and `[?status!=up]` every one that is not, so `checks[?status=down].#` counts them and `checks[?status=down][0].name` names the first; `[?level>=5]`, `>`, `<` and `<=` compare numbers. A filter also looks through an object whose values are all objects, such as lights keyed by number. Nothing after the sign means "not there": `sessions[?playing.title!=]` keeps the sessions that have one. `conclusion || status` is the first of the two that holds something. `assets.sum(download_count)` adds one field across a list, as do `min(...)`, `max(...)` and `avg(...)`; `values.sum()` adds a list of plain numbers, and a field inside another is written with a slash: `features.max(properties/mag)`. A path may use a setting: `switch:{channel}.apower`. |
| `kind` | `number`, `word` or `picture`. |
| `unit`, `scale`, `offset`, `round` | A number is `value * scale + offset`, rounded. |
| `map` | A code to a word: `{0: "off", 1: "on"}`. |
| `match` | A pattern whose first group is the value, for text answers. |
| `url` | For a `picture`: where to fetch it, with `{value}` standing for what `path` found, as in `http://{host}/Items/{value}/Images/Primary`. It is fetched without any password or token, only from a host the person typed in or one the spec's requests name, kept as a file on this machine and fetched again at most every ten minutes. A picture that cannot be fetched is absent. Its `sample` names a picture in `examples/samples/`. Use `{raw}` in place of `{value}` when the answer gives a whole address (`url: "{raw}"`) or a path of its own (`url: "http://{host}{raw}"`): it is put in as it came. A vendor's separate image host is allowed by naming it at the top of the spec: `picture_hosts: [cdn.example.com, "*.images.example.org"]`. |
| `time`, `show` | The value is a moment: `time` is `unix` (seconds), `unix_ms` or `iso`. `show` writes it in this machine's time zone: a pattern from `%H %M %S %I %p %d %m %b %B %a %A %y %Y %j`, such as `"%H:%M"`, or `relative` for "in 3 h" and "5 min ago". The reading is then a word, with the moment in seconds behind it for a rule to compare. A value that names no moment is absent. A bare date is that day on this machine. `local: true` is for a device that reports its own clock with no zone: it is read as this machine's time. |
| `calc` | A number worked out from other readings of the same source, by id: `position_min / length_min * 100`. `+ - * /`, brackets, `min`, `max` and `abs`, and nothing else. It has no `path`. `scale`, `round` and `unit` apply. Absent when a reading it names is absent or it would divide by nothing. An id it names must be letters, digits and `_`. A setting that is a number can be named too, and `km(lat1, lon1, lat2, lon2)` is the distance between two places. `now` is the present in seconds, and a time reading's number is its moment in seconds, so `(next_tide_at - now) / 60` is minutes until it. |
| `bands` | Words for ranges of a number: `[[20, good], [40, fair], [null, poor]]` is good up to and including 20, fair up to 40 and poor beyond. The reading keeps its number, for a bar or a rule, and shows the word. Works on a `calc` too. |
| `absent` | Values the device sends to mean nothing is there, such as `[65535, -32768]` for a sensor that is not fitted. A reading holding one is left out rather than shown as that number. |
| `each` | One reading per item of the list or object at this path. `id`, `name`, `path` and `unit` may use `{key}`, `{index}`, `{item.field}` and a setting. `samples` gives the preview a value per id: `{USD: 1.09, GBP: 0.86}`. |
| `sample`, `moves` | What the editor previews before the source is connected, and whether it wobbles like a measurement. Every plain reading needs a sample. |

**`recorded`** holds an example answer for each request, in the shape the device
really sends. The checker reads every reading out of them, so a spec can be checked
without the device, and they are what the spec was written against.

## Signing in

| `type` | What it does |
|---|---|
| `none` | Nothing. |
| `key` | `value` (default `{api_key}`) sent where `send` says: `{header: X-Api-Key}`, `{query: key}` or `{cookie: ...}`, with an optional `prefix`. |
| `basic` | HTTP basic, from `username` and `password` (default `{username}`, `{password}`). |
| `digest` | HTTP digest, MD5 or SHA-256, answered from the device's challenge. The password never crosses the network. |
| `bearer` | `Authorization: Bearer {token}`, or `value`. |
| `login` | A `request` whose answer holds a `token` (a path) or a `cookie` (a name, where `*` stands for any run of letters, as in `*SID*`, for a server that renames it), sent as `send` says, renewed after `expires` seconds or when a request is refused. A `challenge` request can come first, and `compute` works out values in order from templates, for logins that hash the password with a one-off challenge. `refuse` lists token values that mean it failed. |
| `oauth2` | A `token_url` and a `grant` of `refresh_token`, `password` or `client_credentials`, with the extra `fields` the vendor wants. |
| a named type | Written once in our code, below. |

### Choosing the method

```yaml
auth:
  choose: try                      # or ask
  methods:
    - {id: open, label: No password set on the device, type: none}
    - {id: password, label: Password protected, type: digest, username: admin,
       settings: [password]}
```

The settings form asks "How do you sign in?" and shows only the boxes the chosen
method uses: a method that lists `settings` uses those and the ones no method lists;
one that lists none uses only the ones no method lists. With `try`, the editor tries
each method in order when the source is added and keeps the first that answers. A
method may carry its own `requests` and `readings`, for a device reachable both
locally and through its vendor's cloud.

### Steps

A template hole can be passed through named steps: `{password|md5}`. A whole template
can be too, by writing them after it: `"{method}\n{path}|hmac_sha1(secret)|base64"`.

`md5`, `sha1`, `sha256`, `sha512`, `hmac_md5(key)`, `hmac_sha1(key)`,
`hmac_sha256(key)`, `hmac_sha512(key)`, `base64`, `base64url`, `hex`, `upper`,
`lower`, `urlencode`, `utf16le`.

A hash gives lowercase hex, except to a step that encodes (`base64`, `base64url`,
`hex`), which gets the raw digest: `{body|md5|base64}` is a Content-MD5 header. The
key of an HMAC is the name of a setting or value. A request's `sign` list adds values
worked out from the request itself: `{method}`, `{path}`, `{query}`, `{body}`,
`{content_type}`, `{date}`, `{timestamp}`, `{timestamp_ms}` and `{nonce}`, each with
one value for the whole request. `{{` and `}}` are literal braces.

Any request may also use the clock: `{time.now}` and `{time.ago.86400}` are the present and
so many seconds before it as UTC `2027-01-02T14:30:00`; `{time.unix}` and `{time.unix_ms}` are
the present as a number; `{date.today}`, `{date.plus.7}` and `{date.minus.1}` are days on this
machine's own calendar, as `2027-01-02`.

The list of steps is closed. A new one is a change to the format, not to a spec.

## Named types

Anything that cannot be said as data is a **named type**: a sign-in flow or a
protocol written once in `app/backend/sensors/specs/named.py` and referred to by
name. A spec naming one this version lacks is refused with that reason. This
version has:

| Name | Kind | What it is |
|---|---|---|
| `gigya-token-upgrade` | sign-in | SAP Gigya: log in, then trade the session for a signed token. `params: {host, api_key}`. Renault, Dacia, De'Longhi. |
| `mpd` | protocol | Music Player Daemon's line protocol. Answers `status`, `currentsong`, `stats`. |
| `wifi-qr` | protocol | Asks nothing of anything. Turns the settings `name`, `security`, `password` and `hidden` into the text a phone's camera offers to join, as `qr`, with `name`, `password` and `security` beside it. |
| `modbus-tcp` | protocol | Reads register blocks: `params: {blocks: [{name, unit_id, function, start, count, optional}], decode: {name: {block, at, type: u32/s32/f32/s16/u64/s64, order}}, pause}`. An `optional` block the device refuses is left out and the rest still read; `pause` waits up to 3 seconds after connecting. |

## The rules a spec cannot break

- **No code.** A spec is data. Mechanisms are ours and named.
- **A secret goes only where the person expects.** A spec that asks for an address
  sends its secrets to that address and nowhere else; a spec that names a fixed
  host, such as a vendor's cloud, must not also ask for one. A spec breaking this is
  refused when loaded, and the same check runs on every request.
- **A request carrying a secret is never redirected**, because the secret would go
  on to wherever the redirect pointed.
- **http and https only**, with a size limit on the answer.

## Checking a spec

```
python tools/check_specs.py              # every shipped spec
python tools/check_specs.py my-spec.yaml
python tools/spec_schema.py              # rewrite docs/spec.schema.json
```

The checker validates the spec and reads every reading out of its recorded answers,
and lists the addresses it contacts on its own.
