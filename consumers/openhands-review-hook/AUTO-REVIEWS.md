# Auto Reviews Canvas App

The app and portable runtime live in aiskills. Site configuration, credentials,
and saved selections remain on each hands host. Requires Canvas host API 1 and
the Canvas Extensions backend API (verified on Agent Canvas 1.17.0).

## Behavior

The primary profile handles `review-this`. A single explicit
`review-this:<profile>` label overrides it; multiple explicit labels are rejected.
The GitHub poller skips such a PR, serves the others and posts one note on it
naming the labels (journal: `request skipped`); the Gitea receiver does not
start it either.
The GitHub poller creates one such label per agent profile in every repository
it polls, except for Canvas's `default` profile: Canvas starts its chats from
that profile and may repoint it to another model on its own, so a label for it
would name a reviewer that changes silently. A `review-this:default` label that
already exists is still served like any other.
A plain `review-this` on a PR whose newest review is of an earlier head is not
reviewed again when the change has the same patch identity at both heads (the
`verify-delivery` digest of the forge's three-dot compare diff, so a base-only
update keeps it): the receiver posts a note naming both heads and both
identities, says the previous verdict stands, and labels the request done
without starting a conversation. The note is not a review and never satisfies
a delivery check. Only a review comment by the reviewer's own login counts:
`BOT_NAME` on Gitea, and on GitHub `REVIEW_AUTHOR`, or the token's owner when
it is unset; a review-looking comment by anyone else is ignored. A request for
the same head, an explicit `review-this:<profile>` label, a changed patch, and
any diff that cannot be read or has no identity (binary, empty) get a full
review. On Gitea the compare diff needs Gitea 1.27 or later (`?output=diff`);
an older Gitea answers JSON, so there every request gets a full review.
The configured fallback applies only when the selected profile is the primary.
Each profile carries a reasoning effort: API providers set it on the generated
LLM profile (`none`, `low`, `medium`, `high`, `xhigh`, `max`; `high` is the
SDK default), the Codex account agent encodes it in the ACP model id
(`model/effort`, `low`–`ultra`; that combined id is what the review
signature then shows), and the Claude account agent keeps its adapter default.
A Codex model is offered only the efforts the adapter lists for it (one model
may take `max` and not `ultra`), and saving an effort the chosen model does
not list is refused. A save sends all its roles to the helper in one call:
each provider is asked for its models once, and every role is checked against
that list before the first profile is written, so a refused role leaves no
new profile of another role behind. The page then says which role was
refused and whether its model or its effort is no longer offered (a provider
can drop either between the page's load and the save); reload and choose
again. A saved effort
the model or provider no longer offers stays in the list, marked "not
offered", and Save waits until a person replaces it: it is never turned
into the adapter default on its own. A Codex profile without an effort runs at the adapter's
default, which can be `low`: choose one for reviews. A profile whose own
effort field was set in the Canvas profile editor shows that effort here. Effort support is model-specific on a shared endpoint (on one
proxied endpoint `none` was accepted by one model and rejected by another,
`minimal` by both); the app cannot know this at save time, so a review whose
model rejects the configured effort fails with that reason and points back to
the profile. An optional **secondary** reading profile turns on combined
mode for the default request: the conversation starts on the secondary's
profile (fast, cheap reading of the PR), and the prompt tells the agent to
switch to the primary's LLM profile before forming the frozen scope, so the
review pass, verification and write-up run on the primary, which also signs
the review. This needs the `switch_llm` tool, which only OpenHands-kind (API
provider) agents have, so a secondary requires API providers for both; an
explicit label never uses it. The conversation runs on the secondary's
*agent* (its tools, condenser and the rest); the primary contributes its LLM
profile and the signature, so the two agent profiles must match except for
the LLM profile and the switch tool: the app refuses to save a pair that
differs elsewhere and names the fields, a saved pair that drifted shows the
secondary with a warning and fails the default request with that reason, and
pairs the app generates always match. When the review completes, the runtime
reads which LLM profile the conversation ended on; a review written entirely
on the reading profile (the agent never switched) is still labelled done, but
the PR gets a note comment saying so, since the signature names the primary
model. With no secondary the review is single-profile, exactly as before. A
quota fallback keeps the reading profile when the fallback is itself an API
provider and runs plainly otherwise; a limit that hits the reading profile
before the switch makes the fallback run single-profile.
A review conversation that finishes without posting its comment fails the
request at once (the failure names the conversation so it can be inspected in
Canvas) instead of holding the working label for the whole watch.
On a confirmed quota or rate-limit error the runtime starts one fresh conversation, retaining
the same PR head and recording the original and fallback models in its prompt
and service log. The fallback review must disclose the switch, and the runtime
itself adds a note under it naming the head, the fallback and the primary profile,
once per head and before the done label, also after a restart (journal:
`review done: ... fallback-from=<primary>`). A conversation that finishes because
the codex ACP agent's retries ran out on HTTP 429 (its last action is the finish
message `exceeded retry limit, last status: 429 ...`, not an error event) counts
as a rate-limit error (journal: `review ended on a 429 retry limit`). A rate-limit event confirms throttling, not exhausted credits; the fallback message does not claim otherwise. No loops, no
retry on generic errors, unknown startup outcomes or timeouts. If the head
changes, request a new review. A completed review is recognized by head and
verdict, not merely the presence of the bot marker.

Each label change puts the new state label on before it takes the old one
off, so a PR that hands is handling always carries one of its labels. When a
request is picked up, `hands-reviewing` goes on first, then the request labels
and `hands-reviewed` come off. When a review is done, including after a
restart, `hands-reviewed` goes on first, then `hands-reviewing` comes off. The
forge applies each change as a separate call. Before 1.33.13 the old label
came off first, which left about two seconds with no hands label at all. A
client that read the labels in that gap saw none, took the request for lost,
added `review-this` again, and the same head was reviewed twice. If the first
write of a start (`hands-reviewing`) fails, the request label is still on:
the GitHub poller retries it at the next poll without a comment, and the
Gitea receiver's note says the label is still there.

The settings file contains `revision`, `primary`, nullable `secondary` and
nullable `fallback` — agent profile names only. A file written before 1.13.0
has no `secondary` and reads as None.
The API is its single writer, saves atomically, and rejects stale revisions.
Services read the settings and prompt for each new review; running reviews keep
their snapshot. A missing file preserves the environment's primary with no
fallback; a corrupt file fails closed. Canvas's ordinary conversation default
is independent. The app lists Canvas API providers and installed Claude/Codex
account adapters separately. Successful model lists are cached in memory for the current app session and reused when reopening the page or selecting the provider again. Reload clears the model cache; Test connection refreshes that provider. Failed lookups are retried, and provider edits replace the cached list. The cache is keyed on the provider, not its URL, so a URL changed in Canvas outside the app shows its models after Reload. Selecting an uncached provider fetches its live model list;
authentication failures leave the model picker unavailable. A provider's model
catalog can include models that do not support review tools, so validate a new
model with a small review before using it as the default.

Each provider has List models and Test connection actions independent of reviewer selections. These check discovery, not inference or tool support, and send no inference prompt. API connections can be edited; leave the token blank to retain it. A failed preflight prevents the add/update request, preserving the existing connection. Legacy inline-key profiles remain managed through Canvas profiles.

When the app says "Connection test unavailable" or "Canvas discovery or settings
unavailable", the settings API got no usable answer from the discovery helper,
or could not read or save the settings file. This does not mean the provider
was never contacted: the helper may have reached it before failing (for example
when the provider answers without a model list). The `review-control` service logs one line per
such failure on stderr (`journalctl -u review-control`), for example
`review-control: connection test unavailable: helper timed out after 55 s`. The
reason is fixed text (exit status, timeout, non-JSON output, an error reported
by the helper, or an error type and number), never the helper's output; check it
before changing the provider's URL or credentials.

Add an OpenAI-compatible API provider with its base URL and key/token. The app
tests authentication and model discovery before saving through Canvas's provider-connections API. Test requests pass through the authenticated control endpoint to the container and do not persist credentials. The discovery
helper resolves them inside the existing Canvas container and returns model
IDs only. Redirects are rejected so a provider cannot redirect its key elsewhere.
The helper reads the running agent server's cipher and storage configuration from its process environment inside the container. It uses the encryption key in memory only and fails closed if it cannot identify a unique server configuration. This is required when the entrypoint generates a key that new `docker exec` processes do not inherit. The helper does not persist or expose the key.
No credentials enter review settings. Existing inline-key LLM profiles are also
available; new model variants remain in Canvas's LLM profile store. New provider
connections are preferable when credentials should rotate across model variants.

A connection added in Canvas with the Anthropic provider is spoken to in
Anthropic's own shape: its models are listed at `<base URL>/v1/models` with the
key in `x-api-key` and the `anthropic-version` header (a base URL that already
ends in `/v1` gets no second one), and Test uses the same request for an edited
URL. Keep such a connection's base URL at the host, `https://api.anthropic.com`:
Canvas adds `/v1/messages` to it for every chat. The form here adds
OpenAI-compatible providers only; an endpoint tested before it is saved is asked
the OpenAI way.

Saving reuses a matching agent profile (same provider, model and effort; a
secondary additionally needs the switch tool enabled) or creates a separate
profile for the selected model. Its LLM profile addresses a custom endpoint
(any connection or source profile with a base URL) as `litellm_proxy/<model>`,
an Anthropic connection as `anthropic/<model>` (litellm's own Anthropic
provider, with no effort copy in the extra body) and OpenAI itself as
`openai/<model>`: with `openai/`, litellm reroutes every
tool-and-reasoning step for a model its cost map knows to a Responses endpoint
that proxies do not serve (see UPDATING). For a proxied profile the effort is
also written into litellm's extra body, because the proxy provider drops the
`reasoning_effort` field and a proxied upstream refused every tool call that
arrived without one. A variant saved earlier under the other prefix, or without
the effort body, is never reused or rewritten; the next save builds a fresh one
with a numeric suffix, and the old one can be deleted in Canvas. The profile is
named `review-<model>[-<effort>][-reading]`
(for example `review-gpt-5-6-sol-max` and `review-gpt-5-6-sol-low-reading`; a
numeric suffix resolves a clash with an existing profile, which is never
overwritten). Profiles generated before 1.14.0 keep their `auto-review-<hash>`
names and stay in use because matching is by content, not by name. Generated
profiles are launch choices, not sources: while their source profile exists the
provider list never offers them, even when they carry a copied inline key. Names
starting with `review-` (and `auto-review-`) are reserved for the app; several
hand-made inline-key profiles sharing one endpoint and key count as one source.
A generated API-provider agent profile sets only its LLM profile and the switch
tool, so it runs on the SDK's agent defaults: on SDK 1.49.1 that is the
summarizing condenser at 240 events with no token cap of its own (the SDK still
condenses when a conversation reaches the model's input limit), and no tools or
condenser tuning are taken from a hand-made agent profile of the same source.
This keeps every generated primary and reading profile identical outside the
fields combined mode allows to differ. A generated account-agent profile copies
an existing profile for that agent when there is one, changing only the model,
and otherwise starts from the SDK defaults too.

Deleting a profile in Canvas that the settings still name changes nothing on
disk: the app shows that role with a warning naming what is missing (the agent
profile, or the LLM profile an agent profile references), Save waits for a
replacement, and a default-label review requested meanwhile fails with the same
reason for a broken primary or secondary (a broken fallback is skipped). The
runtime never deletes or rewrites profiles or settings; a person fixes or
replaces them. It does not activate profiles or change Canvas's conversation
default. Failed saves can leave an unused generated profile in Canvas; existing
review settings remain intact. Canvas keeps at most 50 agent profiles and 50 LLM
profiles, and generated ones accumulate because nothing deletes them. A save
that needs a new profile in a full store is refused before anything is written,
with a message giving the count and how many of those profiles Auto Reviews
generated (`review-...`); delete the ones no longer selected in Canvas and save
again. A selection that matches an existing profile still saves. Profiles created from shared connections reference those connections; variants of existing inline-key profiles stay in Canvas's LLM profile store.

### Account logins

An account connection (Claude, Codex) works on a login stored on the hands
host, and such a login ends on its own: a Claude subscription login lasts
about a month. From that moment every review on that account fails, so the
page shows how each account connection's login stands, under its name in
the provider list: valid until when, ending within a week (a warning),
ended, missing, or stored but unreadable for the server (for example a
login made as another user, whose files the Canvas user cannot read). The
discovery helper reads this inside the Canvas container from the adapter's
own login file (`.credentials.json` in the Claude configuration directory,
`auth.json` in the Codex one). It reads whether the tokens are there and the
date the login ends, and returns the state and that date only; no token
value is copied, returned or logged. Codex records no end date, so its line
says only whether a login is present.

When a review fails because its account agent could not authenticate, the
failure comment on the pull request says so and names the fix: log in to
that account again on the hands host, then re-add the label. The journal
logs `review account login failure` with the profile and the conversation.
The agent's own error text is not quoted. No fallback starts for it: the
fallback is for a quota or rate limit.

### Forge reachability

A receiver that cannot reach its forge cannot say so on a pull request, so
the Auto Reviews page says it instead. Each receiver writes its last contact
with the forge to `forge-status-<forge>.json` in `REVIEW_RUNS_DIR` (beside
the run state): whether it worked, when, since when it has been failing, and
the error as short fixed text (`HTTP 502`, `Temporary failure in name
resolution`). The GitHub poller writes it after every poll. The Gitea
receiver writes it after every sweep (below), when a webhook fails on a
forge error, and when a request starts. `GET /api/review-control/status` lists the files, and the page
shows one line per forge: reachable and when it was checked, failing since
when and why, or no contact for more than three check intervals and a
minute, which means the receiver has stopped or hangs. The journal logs
`<forge> reachable again (unreachable since ...)` when an outage ends.

Gitea sends each webhook once, so a request whose webhook came during an
outage, or while the receiver was stopped, used to stay on the PR with
nothing to act on it. The Gitea receiver now also sweeps the org's open PRs
every `SWEEP_MINUTES` (default 5; `0` turns the sweep off) and once at
start: a PR that carries a request label and has no run starts as if its
webhook had come (journal: `request found by the sweep`). A start from the
sweep that fails while the request label is still on only cleans up, as
GitHub's poll does, so the next sweep tries again and the PR gets no comment
on every sweep. GitHub needs no sweep: its poller finds the label on every
poll.

## Model sources and existing profiles

Auto Reviews supports both existing Canvas model profiles and shared API provider
connections. Adding a connection through Auto Reviews stores it in Canvas; Auto
Reviews does not maintain a separate credential store. Its primary and fallback
selections remain independent of Canvas's default conversation model.

Manual chats use models configured in Canvas. Adding a shared API connection
through Auto Reviews does not by itself configure that connection's models for
manual chat; configure the chat model in Canvas separately. Auto Reviews can use
both those existing Canvas profiles and its separately selected provider/model
connections. This separation is intentional.

| Source | How Auto Reviews uses it | Where to edit it |
| --- | --- | --- |
| Existing Canvas model profile with its own API credentials | Appears as an API provider under the profile name; its endpoint supplies the available models | Canvas profile settings |
| Shared Canvas API provider connection, including one added through Auto Reviews | Appears under the connection name; reviewer model profiles reference the shared connection | Edit in Auto Reviews or Canvas provider settings |
| Installed Claude/Codex account connection | Discovers models through the installed account adapter | The account connection's own configuration |

An existing Canvas profile and a newly added connection can coexist for the same
upstream provider. The older profile is still supported; absence of an Edit
button in Auto Reviews does not mean it is an account subscription or unusable.
List models and Test connection work for either API source.

Explicit review labels select an agent profile, which may reference an existing
Canvas model profile or a shared provider connection. Keep that agent profile and
its referenced model profile while the label remains in use. Adding a new provider
connection does not migrate these references or change Canvas's default model.
Do not remove an older profile until its default-model and reviewer references
have been migrated and any required compatibility proxy has been preserved.

### Account adapter version: one pin per site

Auto Reviews lists a Claude or Codex account's models by asking the account
adapter on the container's `PATH` (`claude-agent-acp`, `codex-acp`), so the
list is whatever that adapter's version knows. The adapter an agent-canvas
image bundles can lag behind the models: agent-canvas 1.27.1 bundles
`claude-agent-acp` 0.63.0. A site that needs newer models pins a newer adapter
in one place: a small wrapper mounted over the binary on `PATH`, for example
`exec npx -y @agentclientprotocol/claude-agent-acp@<version> "$@"`.

Every agent profile must then reach the adapter through that binary. A
profile with its own launch command that names a version (`acp_server:
custom` with `acp_command: npx -y @agentclientprotocol/claude-agent-acp@<old>`)
bypasses the wrapper. Auto Reviews still lists the newer models, and picking
one fails when the conversation starts, for example: `API Error: 400 Claude
Code <old> does not support this model; version <new> or newer is required`.
Auto Reviews never changes a command. A new account profile it saves is a
copy of an existing profile of the same provider with only the model changed,
so one versioned command spreads to every profile made after it. Give such a profile the command `claude-agent-acp` (the SDK still
detects it as the Claude provider), or the built-in server without a command,
which the Codex profiles use. Then bumping the wrapper updates every profile.
Auto Reviews warns on a saved role whose profile's command pins its adapter
package to a version (`<package>@<version>`, also as npx's `--package=`) and
names the command to use instead. The warning does not block reviews: such
a profile still runs, on the version it pins.

Two operator traps:

- A wrapper bind-mounted as a single file keeps the inode it had when the
  container started. An editor or `sed -i` that writes a new file leaves the
  container on the old version. Write the file in place (`cat > wrapper`), or
  restart the container while no review runs.
- A new adapter can drop a model id that an existing profile names (0.102.0
  no longer advertises `opus[1m]`). After a bump, compare each profile's model
  with the list Auto Reviews shows, and run a tiny no-tools conversation on
  each account profile in use.

## Install

Do this while both review services are idle. Back up existing receiver scripts,
units, proxy configuration and review settings before changing them. Keep the
Canvas image unchanged during this installation.

1. Copy the seven runtime modules (`review_hook.py`, `github_review_poller.py`,
   `review_runner.py`, `review_policy.py`, `review_control.py`,
   `canvas_discovery.py`, `reasoning_profiles.py`) from `runtime/`
   into the site's existing hooks directory. The service examples use
   `/opt/openhands/hooks`. Keep existing site environment files and rendered
   prompts. Review the adapter defaults and explicitly set forge URL, owner or
   repository scope, bot identity and credential locations for your site.
2. Install `runtime/review-control.service`, load the same Canvas API key and
   profile-directory configuration as the reviewers, and start it. It listens
   on loopback port 8082. `REVIEW_SETTINGS_FILE` overrides the default
   `/opt/openhands/hooks/review-settings.json`; `REVIEW_CONTROL_PORT` changes
   its port. Never commit this site's state or credentials.
   The control service needs Docker access to execute the discovery helper in
   the existing Canvas container. `CANVAS_CONTAINER` defaults to
   `openhands-canvas`. It uses that container's installed SDK and credential
   configuration; no additional Python package or credential store is installed.
3. At the same authenticated Canvas origin, proxy just
   `/api/review-control/*` to `127.0.0.1:8082` before the general Canvas route:

   ```caddy
   handle /api/review-control/* {
       reverse_proxy 127.0.0.1:8082
   }
   ```

   Preserve the client's `X-Session-API-Key`/Bearer header. The API admits
   exactly whom Canvas admits: the site's `LOCAL_BACKEND_API_KEY` at once, and
   otherwise the request's own `X-Session-API-Key` and `Authorization` headers
   (each at most once and on one line, nothing else) are sent to Canvas's `GET /api/settings`
   at `OPENHANDS_API`, and only a 2xx answer admits; any other status, a
   redirect, no complete answer (status and headers) within 5 seconds of the
   start of the check, or no answer at all is a 401. A Canvas that
   checks session keys therefore keeps this API closed to everyone without
   one, and a Canvas that does not (its image sets `OH_SESSION_API_KEYS_0` only
   when it generates the key itself, so a site that sets
   `LOCAL_BACKEND_API_KEY` runs without one) leaves this page as open as the
   rest of Canvas, which only its network then protects. Do not expose the
   settings endpoint another way or add wildcard CORS. Remote Canvas backends
   must use this proxy origin for the app to reach the API.
4. Validate and reload the proxy, restart the two idle reviewer services once
   to load the new code, and verify they stay active.
5. Make `auto-reviews/` available inside the Agent Server container through an
   existing persistent mount, or install directly from this Git repository
   with repo path `consumers/openhands-review-hook/auto-reviews`. In Canvas,
   open **Customize > Apps > Add app** and select the source. New apps install
   disabled. Inspect the source and enable **Auto Reviews**; its page appears
   in the sidebar. It uses the official authenticated request helper and does
   not scrape browser credentials.
6. Select **Codex**, then its advertised Astra model and an effort for primary;
   select **Claude**, then the desired fallback model. Save and reload to
   confirm both selections. For combined mode choose an API provider as
   primary, then a secondary reading profile (an API provider, typically the
   same model at a lower effort); the secondary picker stays disabled while the
   primary is an account agent. For the temporary test configuration choose Opus 5; Fable can be
   selected later without code changes. Set fallback provider to **None** to
   disable retry.

## Verify

Run `python3 -m unittest -v test_review_control test_adapters test_discovery` from `runtime/`, plus
`python3 -m py_compile *.py`. Run `python3 render.py --check` from the consumer
directory. The tests use fake forges and agents and never post a PR comment.
`test_canvas_integration.py` runs only with `OH_PERSISTENCE_DIR`
set to a fresh `/tmp/auto-reviews-test-*/state` directory and `OH_SECRET_KEY` set to an arbitrary test-only value. It creates an encrypted fake
provider and checks model selection, profile reuse, and credential separation
using the real SDK stores. A second case runs the combined-mode chain end to
end: it saves a primary, a secondary and a fallback through the settings API
(the discovery helper runs in-process against the test's stores), then routes a
review with the runner from the profile files that save wrote, and checks that
the conversation starts on the reading profile, switches to the primary's LLM
profile and is signed with the primary's model. Never point it at live
persistence. Both cases need the SDK packages: run them inside the Canvas
container, or in a Python 3.12 virtual environment with the image's versions
(agent-canvas 1.20.0: `openhands-sdk==1.49.1` and
`openhands-agent-server==1.27.1`).

Verify API requests without authentication return 401. In Canvas, save, reload
and confirm both selections persist; a second tab saving an old revision must
receive 409. Verify a tiny no-tools conversation with the fallback profile
before using it for reviews. Test quota handling with a fake Agent Server;
never exhaust real account credits to manufacture a quota failure. A real PR
test posts publicly and must use an explicitly authorized test PR.

### Deployment checks

Before stopping services, check both forges for open PRs carrying
`hands-reviewing`, then confirm their current labels (search indexes can lag).
Also check Canvas for running review conversations. Wait for any active review
to finish. Create a restricted backup directory and copy the hooks directory,
existing control-service unit if present, and proxy configuration into it.
Record its path in the private deployment log.

For the example systemd installation, validate and check services with:

```sh
caddy validate --config /etc/caddy/Caddyfile
systemctl daemon-reload
systemctl enable --now review-control
systemctl reload caddy
systemctl restart review-hook github-review-poller
systemctl is-active review-control review-hook github-review-poller
```

Use the host's existing Canvas authentication when calling these endpoints:

| Request | Expected result |
| --- | --- |
| Unauthenticated `GET /api/review-control/settings` | 401 |
| Authenticated `GET /api/review-control/providers` | API and installed account providers, no credentials |
| Authenticated `GET /api/review-control/status` | One entry per receiver, `ok: true`, `checked` within its interval; the Auto Reviews page shows a "reachable" line for each |
| `GET /api/review-control/models?provider=acp%3Acodex` | Live account model list |
| `PUT /api/review-control/settings` with current revision and selections | Saved profile references and incremented revision |
| `PUT` with a `secondary` selection while the primary is an account agent | 400; nothing prepared or saved |
| A default-request review with a secondary configured | Service log shows `start=<secondary profile> agent-settings=<secondary profile>`, then `switch verified`; the review comment's signature names the primary model. A conversation that never switched logs `review written off the primary` and adds a note comment to the PR naming the profile it ran on |
| `POST /api/review-control/test-provider` with a stored provider ID | Connection status and models; settings and credentials unchanged |
| Repeat the same PUT revision | 409; saved settings unchanged |
| Reload the app | Both saved provider/model selections restored |

For API installation from an existing container mount, call
`POST /api/canvas-extensions/install` with
`{"source":"/projects/auto-reviews"}` after placing the two package files there.
Then call `PATCH /api/canvas-extensions/installed/auto-reviews` with
`{"enabled":true}`. This is equivalent to installing and enabling through
Customize > Apps. Neither operation requires a Canvas container restart.

The browser fixture in `tests/test_extension.html` exercises the actual
extension module with fake APIs. Open it with a local static file server, or
headless Chrome with file-module access enabled. A successful run displays
`PASS` for the efforts per model, the account login lines, the forge contact lines, selection restore, provider changes, save, provider creation
(and the request that tests it), provider edits (the connection they update,
and leaving edit mode), a token of spaces refused, credential clearing, HTML escaping, failure handling,
reload, Test connection refreshing the model list, connection-test errors
shown the same whether the host's request helper resolves or throws, and unsaved reviewer
choices surviving a provider edit. This fixture
checks UI behavior; repeat Save/Reload in the installed Canvas app to check its
host integration.

## Upgrade and rollback

Update app and runtime together from a pinned aiskills revision. Code changes
need a service restart; prompt and selection changes do not with this runtime.
The app uses the current beta Canvas API, so check it after Canvas upgrades.

For rollback, disable the app, restore the old scripts/units and proxy
configuration, and restart the idle reviewers. The settings file is
backward-compatible only while no secondary has been saved: 1.13.0 writes
`secondary` into the file only when one is set, and a pre-1.13 runtime rejects
the key — before rolling back, set the secondary to None and save once, or
remove the `secondary` entry from the file by hand. Keep provider credentials and
profiles intact. A receiver restart during a review is safe from 1.18.0: each
run is recorded in `REVIEW_RUNS_DIR` (default `/opt/openhands/hooks`,
`review-runs-gitea.json` and `review-runs-github.json`) once its conversation
exists, and the restarted service re-attaches its watcher (journal:
`review resume`, then `review resumed`) with the same head and deadline. A run
resumed after its deadline reads its conversation once, so a quota error while
the service was down still starts the fallback. A run whose review was posted
but whose `hands-reviewing` label could not be removed, because the forge was
down until the deadline, stays recorded (journal: `posted review kept for the
next start`), and the next start labels it done. Only a
run that was never recorded (a write to that directory failed, or a pre-1.18
runtime started it) falls back to the older recovery: completed when its review
comment is already posted for the current head, failed otherwise. The Canvas
container is different: restarting it ends every conversation, so keep that
restart for an idle moment.

A review is watched until its deadline (`WATCH_MINUTES`, 45 by default). A
forge read that fails transiently is tried up to three times in all, each
with a 20-second timeout (per page: a read of a long comment list fetches
several pages, each retried on its own), and one poll makes several reads, so
a watch can end a few minutes past its deadline in the worst case, longer on
a PR with many pages of comments. A TLS certificate that
fails verification is not retried, since waiting does not fix it: the run
ends at once and is logged (`review failed … URLError`). When it is the
forge's own certificate, the failure comment and the label change cannot be
posted either, so the PR keeps `hands-reviewing` and needs a look by hand.

If the control service did not exist before this installation, stop and disable
it during rollback; otherwise restore its previous unit. After restoring the
proxy configuration, validate it before reloading Caddy. Reload systemd and
start the two reviewer services, then check that both are active. Keep the
provider connections and generated profiles: deleting them can break other
Canvas users and is unnecessary to restore the old review runtime.
