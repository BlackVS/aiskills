export function activate(host) {
  if (host.apiVersion !== "1") throw new Error("Auto Reviews requires Canvas host API 1");
  const modelCache = new Map();
  // Keyed on the provider id only: the URL typed in the editor and the one the inventory returns
  // may differ in form (a trailing slash), and a key built from either would miss the other.
  // A provider edit replaces its entry; Reload clears them all.
  const cacheKey = provider => provider.id;
  const request = (path, method = "GET", body) => host.agentServer.request({path, method, ...(body === undefined ? {} : {body})});
  // The connection test answers {ok: true, models} or {ok: false, message}, the latter also with
  // an error status. Canvas's request helper throws on an error status, an HttpError carrying the
  // parsed body in `response` (observed on agent-canvas 1.20.0); only that body's message is taken
  // from it, so a thrown answer is never a success. Only ok: true with a model list is a success,
  // and only a string message is shown.
  const UNAVAILABLE = 'Connection test unavailable. Try again.';
  async function testProvider(body) {
    let data = null;
    try { data = await request('/api/review-control/test-provider', 'POST', body); }
    catch (error) { data = {ok: false, message: error?.response?.message}; }
    if (data?.ok === true && Array.isArray(data.models)) return data;
    return {ok: false, message: typeof data?.message === 'string' && data.message ? data.message : UNAVAILABLE};
  }
  function providerModels(provider) {
    const key = cacheKey(provider);
    if (!modelCache.has(key)) {
      const pending = request('/api/review-control/models?provider=' + encodeURIComponent(provider.id))
        .then(data => {
          if (!data.models.length) throw new Error('This provider returned no models.');
          return data;
        }).catch(error => {
          if (modelCache.get(key) === pending) modelCache.delete(key);
          throw error;
        });
      modelCache.set(key, pending);
    }
    return modelCache.get(key);
  }
  return host.registerPage("settings", ({ container }) => {
    let disposed = false, revision, savedSelection, savedControls, providers = [], selections = {}, busy = false, editingProvider = null;
    let progressTimer, busyStartedAt;
    const root = document.createElement("section");
    root.style.cssText = "max-width:760px;margin:32px auto;padding:24px;font:inherit;line-height:1.6";
    root.className = "auto-reviews";
    root.innerHTML = `<style>
      .auto-reviews h1 {font-size:26px;font-weight:650;margin:0 0 12px;line-height:1.25}
      .auto-reviews h2 {font-size:20px;font-weight:600;margin:28px 0 12px}
      .auto-reviews p {margin:12px 0}
      .auto-reviews fieldset {min-width:0;border:1px solid GrayText;border-radius:10px;padding:12px 16px;margin:20px 0}
      .auto-reviews legend {padding:0 6px;font-weight:600}
      .auto-reviews input,.auto-reviews select {box-sizing:border-box;font:inherit}
      .auto-reviews select option {color:CanvasText;background-color:Canvas}
      .auto-reviews button {display:inline-block;padding:9px 16px;margin:4px 8px 4px 0;border:1px solid GrayText;border-radius:7px;background:ButtonFace;color:ButtonText;font:inherit;font-weight:600;cursor:pointer}
      .auto-reviews [hidden] {display:none}
      .auto-reviews button:hover:not(:disabled) {filter:brightness(1.1)}
      .auto-reviews button:disabled,.auto-reviews select:disabled {opacity:.55;cursor:default}
      .auto-reviews button.needs-save:not(:disabled) {background:Highlight;color:HighlightText;border-color:Highlight}
      .auto-reviews [data-unsaved] {font-size:14px;font-weight:600;margin-left:4px}
      .auto-reviews {--auto-reviews-error:#c5221f;--auto-reviews-caution:#8a5a00}
      @supports (color:light-dark(red,red)) {.auto-reviews {--auto-reviews-error:light-dark(#c5221f,#f28b82);--auto-reviews-caution:light-dark(#8a5a00,#fdd663)}}
      .auto-reviews [data-warning]:not(:empty),.auto-reviews [data-blocked] {color:var(--auto-reviews-error);border-left:4px solid var(--auto-reviews-error);background:color-mix(in srgb,var(--auto-reviews-error) 10%,transparent);padding:6px 10px;border-radius:4px;font-weight:600}
      .auto-reviews [data-warning]:not(:empty)::before {content:"⚠︎  "}
      .auto-reviews [data-advisory]:not(:empty) {color:var(--auto-reviews-caution);border-left:4px solid var(--auto-reviews-caution);background:color-mix(in srgb,var(--auto-reviews-caution) 10%,transparent);padding:6px 10px;border-radius:4px}
      .auto-reviews [data-blocked] p {margin:0}
      .auto-reviews [data-blocked] ul {list-style:disc inside;margin:4px 0 0}
      .auto-reviews select[aria-invalid=true] {border:2px solid var(--auto-reviews-error) !important;box-shadow:0 0 0 2px color-mix(in srgb,var(--auto-reviews-error) 25%,transparent)}
      .auto-reviews [data-forges]>li[data-problem],.auto-reviews [data-login][data-problem] {color:var(--auto-reviews-error)}
      .auto-reviews :is(button,select,input,summary):focus-visible {outline:2px solid Highlight;outline-offset:3px}
      .auto-reviews ul {list-style:none;padding:0;margin:0 0 16px}
      .auto-reviews [data-providers]>li {padding:10px 12px;border:1px solid GrayText;border-radius:7px;margin:8px 0}
      .auto-reviews [data-model-list] {margin:6px 0 0;max-height:300px;overflow:auto}
      .auto-reviews [data-model-list]>li {padding:0;border:0;margin:0;overflow-wrap:anywhere}
      .auto-reviews details {border:1px solid GrayText;border-radius:10px;padding:12px 16px;margin-top:20px}
      .auto-reviews summary {display:list-item;list-style:disclosure-closed inside;font-weight:600;cursor:pointer;padding:4px}
      .auto-reviews details[open]>summary {list-style-type:disclosure-open}
      .auto-reviews [data-feedback] {position:sticky;top:0;z-index:1;display:flex;align-items:center;gap:10px;padding:12px 14px;margin:16px 0;border:1px solid GrayText;border-radius:8px;background:Canvas;color:CanvasText;min-height:24px}
      .auto-reviews [data-spinner] {display:none;width:16px;height:16px;flex-shrink:0;border:2px solid currentColor;border-right-color:transparent;border-radius:50%}
      .auto-reviews[data-busy=true] [data-spinner] {display:inline-block;animation:auto-reviews-spin .8s linear infinite}
      .auto-reviews [data-elapsed] {margin-left:auto;white-space:nowrap;font-size:13px}
      .auto-reviews [data-forges] {margin:12px 0;font-size:14px}
      .auto-reviews [data-forges]>li[data-problem] {font-weight:600}
      .auto-reviews [data-login] {margin:4px 0;font-size:14px}
      .auto-reviews [data-login][data-problem] {font-weight:600}
      @keyframes auto-reviews-spin {to {transform:rotate(360deg)}}
      @media (prefers-reduced-motion:reduce) {.auto-reviews[data-busy=true] [data-spinner] {animation:none}}
    </style><h1>Auto Reviews</h1>
      <p>Choose a provider, model and reasoning effort for automatic pull request reviews.</p>
      <ul data-forges aria-live="polite" hidden></ul>
      <div data-feedback><span data-spinner aria-hidden="true"></span><span role="status" aria-live="polite">Loading saved settings and provider connections…</span><span data-elapsed aria-hidden="true"></span></div>
      <form data-review><p data-warning="settings" role="alert"></p><fieldset><legend>Primary reviewer</legend><label>Provider <select name="primaryProvider"></select></label><label>Model <select name="primaryModel"></select></label><label>Reasoning effort <select name="primaryEffort"></select></label><p data-warning="primary" role="alert"></p><p data-advisory="primary" role="status"></p></fieldset>
      <fieldset><legend>Secondary reading profile</legend><label>Provider <select name="secondaryProvider"></select></label><label>Model <select name="secondaryModel"></select></label><label>Reasoning effort <select name="secondaryEffort"></select></label><p data-secondary-hint></p><p data-warning="secondary" role="alert"></p><p data-advisory="secondary" role="status"></p></fieldset>
      <p>With a secondary profile the review runs in combined mode: the conversation reads the PR on the secondary (fast) profile, then switches to the primary for the review pass, verification and write-up, and the primary signs the review. None keeps the single-profile review.</p>
      <fieldset><legend>Fallback reviewer</legend><label>Provider <select name="fallbackProvider"></select></label><label>Model <select name="fallbackModel"></select></label><label>Reasoning effort <select name="fallbackEffort"></select></label><p data-warning="fallback" role="alert"></p><p data-advisory="fallback" role="status"></p></fieldset>
      <p>On a confirmed quota or rate-limit error, retry once with the fallback, then stop.</p>
      <p>Settings apply to new reviews. An explicit reviewer label on a PR overrides the primary; fallback applies only when that reviewer is the configured primary. Canvas's conversation model is independent.</p>
      <button type="submit">Save settings</button> <button type="button" data-revert title="Discard unsaved edits and restore your last loaded or saved selections">Revert changes</button> <button type="button" data-reload title="Fetch saved settings and available models from the server; discards unsaved edits">Reload</button><span data-unsaved aria-live="polite"></span>
      <div data-blocked role="status" aria-live="polite" hidden><p>Save is unavailable until:</p><ul></ul></div></form>
      <h2>Providers</h2><ul data-providers></ul>
      <details data-provider-editor><summary>Add API provider</summary><form data-provider>
      <label>Name <input name="display_name" required maxlength="128" placeholder="My provider"></label>
      <label>API base URL <input name="base_url" type="url" required placeholder="https://provider.example/v1"></label>
      <label>API key or token <input name="api_key" type="password" required autocomplete="off"></label>
      <p>Use an OpenAI-compatible API endpoint. Credentials are saved in Canvas's provider connections. Claude and Codex use their installed account connections.</p>
      <p>Test connection checks authentication and the model list without sending an inference request. Add provider saves only after this check passes.</p><button type="button" data-test-new>Test connection</button><button type="submit">Add provider</button><button type="button" data-cancel-edit hidden>Cancel edit</button><p data-new-result role="status"></p></form></details>`;
    for (const el of root.querySelectorAll("label")) el.style.cssText = "display:block;margin:12px 0";
    for (const el of root.querySelectorAll("input,select")) el.style.cssText = "display:block;width:100%;padding:10px;color:CanvasText;background:Canvas;border:1px solid #888;border-radius:6px";
    container.append(root);
    // Native option menus need an explicit color scheme; transparent controls
    // otherwise inherit light text while the browser opens a white popup.
    function syncTheme() {
      const rgb = getComputedStyle(root).color.match(/[\d.]+/g)?.slice(0, 3).map(Number);
      if (rgb?.length === 3) root.style.colorScheme =
        (rgb[0] * 0.2126 + rgb[1] * 0.7152 + rgb[2] * 0.0722) > 128 ? "dark" : "light";
    }
    const themeObserver = new MutationObserver(syncTheme);
    for (let ancestor = root.parentElement; ancestor; ancestor = ancestor.parentElement) {
      themeObserver.observe(ancestor, {attributes: true, attributeFilter: ["class", "style", "data-theme"]});
    }
    const systemTheme = matchMedia("(prefers-color-scheme: dark)");
    systemTheme.addEventListener("change", syncTheme);
    syncTheme();
    const form = root.querySelector("[data-review]"), add = root.querySelector("[data-provider]");
    const status = root.querySelector('[data-feedback] [role="status"]');  // the page's message line, not a row's or a list's

    const roles = ['primary', 'secondary', 'fallback'];
    const select = (role, type) => form.elements[role + type];
    const message = text => { if (!disposed) status.textContent = text; };
    const providerOf = id => providers.find(item => item.id === id);
    // The inventory row says whether an agent can be a reading profile; older servers omit the field.
    const switchable = id => { const p = providerOf(id); return !!p && (p.switchable ?? p.kind === 'api'); };
    // The efforts a role can choose: the provider's, narrowed to the chosen model's where the server lists them per
    // model. The model's list travels on its option, so it is restored with the option and cannot go stale.
    const effortsOf = role => {
      const all = providerOf(select(role, 'Provider').value)?.efforts || [];
      const listed = select(role, 'Model').selectedOptions[0]?.dataset.efforts;
      return listed === undefined ? all : all.filter(effort => listed.split(',').includes(effort));
    };
    // A saved effort the chosen model no longer takes stays visible until a person replaces it.
    const lostEffort = role => select(role, 'Effort').selectedOptions[0]?.dataset.unavailable !== undefined;
    const effortSelectable = role => effortsOf(role).length > 0 || !!select(role, 'Effort').querySelector('option[data-unavailable]');
    function currentSelection() {
      const choice = role => select(role, 'Provider').value ? {provider: select(role, 'Provider').value, model: select(role, 'Model').value, effort: select(role, 'Effort').value || null} : null;
      return {primary: choice('primary'), secondary: choice('secondary'), fallback: choice('fallback')};
    }
    const roleNames = {primary: 'Primary reviewer', secondary: 'Secondary reading profile', fallback: 'Fallback reviewer'};
    // Why the current selection cannot be saved, one entry per reason: {role, field, text}. `field`
    // names the select to mark (Provider, Model or Effort), or is null where no single select is at
    // fault; a reason that concerns several roles lists their selects in `marks` instead. These are the only rules for a valid selection: validSelection() is "no reasons", so the
    // reasons shown next to Save are exactly what keeps it disabled.
    function selectionProblems() {
      const current = currentSelection(), problems = [];
      const add = (role, field, text) => problems.push({role, field, text});
      for (const slot of [...roles, 'settings']) {  // a blocking warning (role="alert") stands until a person acts on it
        if (!root.querySelector(`[data-warning="${slot}"]`)?.textContent) continue;
        add(slot === 'settings' ? null : slot, null, slot === 'settings' ? 'The saved settings need attention; see the warning above the reviewers.'
          : `${roleNames[slot]}: see the warning under it.`);
      }
      if (!current.primary) add('primary', 'Provider', 'Primary reviewer: choose a provider.');
      for (const role of roles) {
        const item = current[role];
        if (!item) continue;
        if (!providerOf(item.provider)) {  // an 'unavailable' sentinel never saves
          add(role, 'Provider', `${roleNames[role]}: choose a provider; the saved one is not available.`);
          continue;
        }
        if (!item.model) {
          const unadvertised = select(role, 'Model').selectedOptions[0]?.dataset.unadvertised;
          add(role, 'Model', unadvertised ? `${roleNames[role]}: choose a model; the saved model "${unadvertised}" is no longer offered by this provider.`
            : `${roleNames[role]}: choose a model.`);
        }
        if (lostEffort(role)) add(role, 'Effort', `${roleNames[role]}: choose a reasoning effort; the saved one is not offered for this model.`);
      }
      // Identical choices, by value: each group of two or more is one reason naming its roles. A role without
      // a model is left out: it has its own "choose a model" reason above, and two different saved models
      // that both stopped being advertised would otherwise read as "the same".
      const alike = new Map();
      for (const role of roles) if (current[role]?.model) {
        const key = JSON.stringify(current[role]);
        alike.set(key, [...(alike.get(key) || []), role]);
      }
      for (const group of alike.values()) if (group.length > 1) problems.push({role: null, field: null, marks: group.map(role => [role, 'Model']),
        text: `${group.map(role => roleNames[role]).join(' and ')} have the same provider, model and effort; each role needs its own choice.`});
      if (current.secondary && current.primary && !(switchable(current.primary.provider) && switchable(current.secondary.provider)))
        add('secondary', 'Provider', 'Secondary reading profile: the primary and the secondary must both be API providers.');
      return problems;
    }
    const validSelection = () => selectionProblems().length === 0;
    function syncSecondary() {
      const primary = select('primary', 'Provider').value, unknown = !!primary && !providerOf(primary);
      const allowed = switchable(primary) || unknown;  // an unavailable primary keeps the saved secondary until a person decides
      const picker = select('secondary', 'Provider');
      if (!allowed && picker.value) {  // the cleared choice takes its warning with it: nothing is left to replace
        picker.value = ''; select('secondary', 'Model').replaceChildren(); select('secondary', 'Effort').replaceChildren();
        root.querySelector('[data-warning="secondary"]').textContent = '';
        root.querySelector('[data-advisory="secondary"]').textContent = '';
      }
      picker.disabled = busy || !allowed;
      select('secondary', 'Model').disabled = busy || !allowed || !picker.value;
      select('secondary', 'Effort').disabled = busy || !allowed || !picker.value || !effortSelectable('secondary');
      root.querySelector('[data-secondary-hint]').textContent = allowed ? '' : 'Available when the primary is an API provider; account agents cannot switch models mid-review.';
    }
    const hasChanges = () => savedSelection !== undefined && JSON.stringify(currentSelection()) !== savedSelection;
    function rememberSaved() {
      savedSelection = JSON.stringify(currentSelection());
      savedControls = [...form.querySelectorAll('select')].map(control => ({
        name: control.name, value: control.value,
        options: [...control.options].map(option => ({text: option.text, value: option.value, data: {...option.dataset}}))
      }));
    }
    function updateSave() {
      const changed = hasChanges(), problems = selectionProblems(), valid = problems.length === 0;
      const save = form.querySelector('[type="submit"]');
      save.disabled = busy || revision === undefined || !changed || !valid;
      // Say why, and mark the select at fault; not while loading or working, when choices are still filling in.
      const shown = busy || revision === undefined ? [] : problems;
      for (const control of form.querySelectorAll('select')) control.removeAttribute('aria-invalid');
      for (const problem of shown) {
        for (const [role, field] of problem.marks || (problem.role && problem.field ? [[problem.role, problem.field]] : []))
          select(role, field).setAttribute('aria-invalid', 'true');
      }
      const blocked = root.querySelector('[data-blocked]');
      blocked.querySelector('ul').replaceChildren(...shown.map(problem => {
        const row = document.createElement('li');
        row.textContent = problem.text;  // text only: a saved model's name comes from the server
        return row;
      }));
      blocked.hidden = !shown.length;
      save.classList.toggle('needs-save', changed);
      root.querySelector('[data-revert]').disabled = busy || !changed;
      root.querySelector('[data-unsaved]').textContent = changed ? 'Unsaved changes' : '';
    }
    function lock(value) {
      busy = value;
      root.dataset.busy = String(value);
      form.setAttribute('aria-busy', String(value));
      add.setAttribute('aria-busy', String(value));
      const elapsed = root.querySelector('[data-elapsed]');
      if (value && progressTimer === undefined) {
        busyStartedAt = Date.now();
        elapsed.textContent = 'Working…';
        progressTimer = setInterval(() => {
          elapsed.textContent = Math.floor((Date.now() - busyStartedAt) / 1000) + 's';
        }, 1000);
      } else if (!value) {
        clearInterval(progressTimer); progressTimer = undefined; elapsed.textContent = '';
      }
      for (const el of root.querySelectorAll("button,input,select")) el.disabled = value;
      if (!value) {
        for (const role of roles) {
          select(role, "Model").disabled = !select(role, "Provider").value;
          select(role, "Effort").disabled = !effortSelectable(role);
        }
        syncSecondary();
      }
      updateSave();
    }
    // `saved`: `current` is a stored choice, not one a person is making now.
    function efforts(role, current, saved) {
      const picker = select(role, 'Effort'), provider = providerOf(select(role, 'Provider').value);
      picker.replaceChildren();
      if (!provider) return;
      const options = effortsOf(role);
      if (provider.kind !== 'api') picker.add(new Option(options.length ? 'Adapter default' : 'Adapter default (not selectable)', ''));
      for (const effort of options) picker.add(new Option(effort, effort));
      picker.value = current && options.includes(current) ? current : provider.kind === 'api' ? (options.includes('high') ? 'high' : options[0] || '') : '';
      if (saved && current && !options.includes(current)) {  // never replaced silently: the adapter default may be far lower
        const lost = new Option(current + ' (not offered for this model; choose an effort)', current, true, true);
        lost.dataset.unavailable = ''; picker.add(lost);
      }
      picker.disabled = busy || !effortSelectable(role);
    }
    async function models(role, current, effort) {
      const provider = select(role, "Provider").value, model = select(role, "Model");
      model.replaceChildren(); efforts(role, effort);
      if (!provider) return;
      const providerName = providers.find(item => item.id === provider)?.name || provider;
      message(`Fetching ${role} models from ${providerName}… Provider discovery can take a few seconds.`);
      model.add(new Option('Loading models…', ''));
      let data;
      try { data = await providerModels(providers.find(item => item.id === provider) || {id: provider}); }
      catch (error) {
        if (!disposed) model.replaceChildren(new Option('Models unavailable', ''));
        throw error;
      }
      if (disposed) return;
      model.replaceChildren();
      for (const item of data.models) {
        const option = new Option(item.label, item.id);
        if (Array.isArray(item.efforts)) option.dataset.efforts = item.efforts.join(',');
        model.add(option);
      }
      if (current && data.models.some(m => m.id === current)) model.value = current;
      else if (current) {  // kept visible, never replaced silently: a person chooses the new model
        const lost = new Option(current + " (not advertised; choose a model)", "", true, true);
        lost.dataset.unadvertised = current; model.add(lost);
      }
      if (!data.models.length) throw new Error("This provider returned no models.");
      efforts(role, effort, true);  // now for the chosen model
    }
    // The receivers' contact with their forges. An outage cannot be reported on a pull request,
    // so it shows here; a server without the status endpoint shows nothing.
    const forgeNames = {github: 'GitHub', gitea: 'Gitea'};
    const when = seconds => new Date(seconds * 1000).toLocaleString();
    function forgeLine(f) {
      const name = forgeNames[f.forge] || f.forge;
      if (!f.ok && !f.checked) return `${name}: ${f.error || 'status unreadable'}.`;
      if (!f.ok) return `${name}: failing since ${when(f.since ?? f.checked)}` + (f.error ? ` (${f.error})` : '')
        + `, last tried ${when(f.checked)}. Review requests made meanwhile start once it works again.`;
      if (f.stale) return `${name}: no contact since ${when(f.checked)}. Its receiver may have stopped; check the service.`;
      return `${name}: reachable, checked ${when(f.checked)}.`;
    }
    async function loadStatus() {
      let data;
      try { data = await request('/api/review-control/status'); } catch { return; }
      if (disposed || !Array.isArray(data?.forges)) return;
      const list = root.querySelector('[data-forges]');
      list.replaceChildren(...data.forges.map(f => {
        const row = document.createElement('li');
        row.textContent = forgeLine(f);  // text only: the error comes from the server
        if (!f.ok || f.stale) row.dataset.problem = '';
        return row;
      }));
      list.hidden = !data.forges.length;
    }
    const statusTimer = setInterval(loadStatus, 60000);
    async function load(force = false, pending = null) {
      if (force) modelCache.clear();
      lock(true); message("Loading saved settings and provider connections…");
      loadStatus();
      try {
        const [settings, inventory] = await Promise.all([request('/api/review-control/settings'), request('/api/review-control/providers')]);
        if (disposed) return;
        revision = settings.settings.revision; providers = inventory.providers; selections = inventory.selections;
        const available = new Set(providers.map(cacheKey));
        for (const key of modelCache.keys()) if (!available.has(key)) modelCache.delete(key);
        const list = root.querySelector('[data-providers]'); list.replaceChildren();
        for (const p of providers) list.append(providerRow(p));
        const failures = [];
        for (const role of roles) {
          const picker = select(role, 'Provider'); picker.replaceChildren();
          if (role === 'fallback') picker.add(new Option('None — stop on usage limit', ''));
          if (role === 'secondary') picker.add(new Option('None — single-profile review', ''));
          for (const p of providers) { if (role === 'secondary' && !p.switchable) continue; picker.add(new Option(p.name + (p.kind === 'subscription' ? ' (account)' : ' (API)'), p.id)); }
          const name = settings.settings[role], current = selections[name];
          // A saved profile that was deleted or broken in Canvas is shown, never dropped or repaired: a person replaces or fixes it.
          const fix = 'Choose a replacement, or fix the profile in Canvas and reload.';
          root.querySelector(`[data-warning="${role}"]`).textContent =
            settings.problems?.[role] ? `Saved ${role} profile "${name}" cannot run: ${settings.problems[role]}. ${fix}`
            : current?.problem ? `Saved ${role} profile "${name}" references ${current.problem}. ${fix}`
            : name && !current ? `Saved ${role} profile "${name}" no longer exists. ${fix}`
            : current && !providers.some(p => p.id === current.provider) ? `The provider of saved ${role} profile "${name}" is not available. ${fix}` : '';
          // Advisory, never blocking: the profile runs, on the adapter version its own launch command pins.
          // It has its own line, which validSelection() does not read, so Save stays available.
          root.querySelector(`[data-advisory="${role}"]`).textContent =
            current?.warning && !root.querySelector(`[data-warning="${role}"]`).textContent ? `Saved ${role} profile "${name}": ${current.warning}.` : '';
          if (current) {
            if (!providers.some(p => p.id === current.provider)) picker.add(new Option(current.provider + ' (unavailable)', current.provider));
            picker.value = current.provider;
          } else if (settings.settings[role]) {
            picker.add(new Option(settings.settings[role] + ' (unavailable)', 'unavailable'));
            picker.value = 'unavailable';
          } else picker.value = '';
          if (!providerOf(picker.value)) { select(role, 'Model').replaceChildren(); select(role, 'Effort').replaceChildren(); continue; }  // nothing to discover for a missing provider
          try { await models(role, current?.model, current?.effort); } catch { failures.push(role); }
        }
        syncSecondary();
        rememberSaved();
        root.querySelector('[data-warning="settings"]').textContent = settings.problems?.settings ? `Saved settings cannot be used: ${settings.problems.settings}` : '';
        // Unsaved reviewer choices made before a provider edit survive the reload, still unsaved.
        // A restored choice that replaces the saved one clears that role's warning, as choosing
        // it in the picker did; a role left as saved (or skipped) keeps its warning.
        if (pending) {
          const saved = JSON.parse(savedSelection);
          for (const role of roles) {
            const picker = select(role, 'Provider'), choice = pending[role];
            if (JSON.stringify(choice) === JSON.stringify(saved[role])) continue;
            if (choice && ![...picker.options].some(option => option.value === choice.provider)) continue;
            picker.value = choice ? choice.provider : '';
            root.querySelector(`[data-warning="${role}"]`).textContent = '';
            root.querySelector(`[data-advisory="${role}"]`).textContent = '';
            root.querySelector('[data-warning="settings"]').textContent = '';
            try { await models(role, choice?.model, choice?.effort); } catch { failures.push(role); }
          }
          syncSecondary();
        }
        const attention = [...roles, 'settings'].some(role => root.querySelector(`[data-warning="${role}"]`).textContent)
          || roles.some(role => root.querySelector(`[data-advisory="${role}"]`).textContent);
        message(failures.length ? 'Could not fetch ' + failures.join(' and ') + ' models. Check the provider connection in Canvas, then reload.'
          : attention ? 'A saved profile needs attention; see the warning under its role.' : 'Current automatic review settings.');
      } catch { message('Could not load settings. Check the connection and reload.'); }
      finally { if (!disposed) lock(false); }
    }
    for (const role of roles) {
      select(role, 'Provider').onchange = async () => {
        root.querySelector(`[data-warning="${role}"]`).textContent = '';
        root.querySelector(`[data-advisory="${role}"]`).textContent = '';
        root.querySelector('[data-warning="settings"]').textContent = '';
        lock(true); message('Fetching available models…');
        try { await models(role); message('Models loaded. Save to apply your selection.'); }
        catch { message('Could not discover models. Check the provider URL, credentials, or account login in Canvas.'); }
        finally { if (!disposed) lock(false); }
      };
      select(role, 'Model').onchange = () => {  // the new model may take other efforts: keep the chosen one where it does
        efforts(role, select(role, 'Effort').value); syncSecondary(); updateSave();
      };
      select(role, 'Effort').onchange = () => {  // a replaced unavailable effort leaves the list: it is no choice to return to
        select(role, 'Effort').querySelector('option[data-unavailable]:not(:checked)')?.remove();
        updateSave();
      };
    }
    form.onsubmit = async event => {
      event.preventDefault(); if (busy || !hasChanges()) return;
      const {primary, secondary, fallback} = currentSelection();
      if (!validSelection()) { message('Choose a primary; secondary and fallback must differ from it, and a secondary needs API providers on both.'); return; }
      lock(true); message('Saving settings…');
      try {
        const data = await request('/api/review-control/settings', 'PUT', {revision, primary, secondary, fallback});
        if (!disposed) { revision = data.settings.revision; rememberSaved(); for (const slot of [...roles, 'settings']) root.querySelector(`[data-warning="${slot}"]`).textContent = ''; for (const role of roles) root.querySelector(`[data-advisory="${role}"]`).textContent = ''; }
        message('Saved. New reviews will use these settings.');
      } catch (error) {  // the settings API's own text (a full profile store, a changed revision) says what to do
        const text = error?.response?.error;
        message(typeof text === 'string' && text ? text : 'Could not save. Settings may have changed, or provider discovery failed. Reload before trying again.');
      }
      finally { if (!disposed) lock(false); }
    };
    // One provider row. Each button carries an explicit action key; the handler dispatches on the
    // key, never on the caption, so a reworded caption cannot change what a button does.
    // An account connection's login, as the server read it: its state and when it ends, never a
    // token. A login ends on its own date and reviews on that account fail from then on, so the
    // row warns a week ahead. A server that reports no login, or a state unknown here, shows no line.
    const LOGIN_WARN_DAYS = 7;
    function loginLine(login) {
      const again = 'Log in to this account again on the hands host';
      const left = login.expires == null ? null : Math.floor((login.expires - Date.now() / 1000) / 86400);
      let text, problem = true;
      if (login.state === 'missing') text = `No login found. ${again}; reviews on this account fail until then.`;
      else if (login.state === 'unreadable') text = 'The login is stored, but the server cannot read it: check the owner and the mode of its file on the hands host. Reviews on this account fail until it can.';
      else if (login.state === 'ended' || (login.state === 'present' && left != null && left < 0))
        text = `Login ended${left != null && left < 0 ? ' on ' + when(login.expires) : ''}. ${again}; reviews on this account fail until then.`;  // a cleared login may still carry a later date
      else if (login.state !== 'present') return null;
      else if (left != null && left < LOGIN_WARN_DAYS) text = `Login ends in ${left ? left + (left === 1 ? ' day' : ' days') : 'less than a day'}, on ${when(login.expires)}. ${again} before then, or its reviews will fail.`;
      else { problem = false; text = left == null ? 'Login present.' : `Login valid until ${when(login.expires)} (${left} days).`; }
      const line = document.createElement('div');
      line.dataset.login = login.state; line.textContent = text;
      if (problem) { line.dataset.problem = ''; line.setAttribute('role', 'alert'); }
      return line;
    }
    function providerRow(p) {
      const item = document.createElement('li');
      const title = document.createElement('div');
      title.textContent = p.name + (p.kind === 'subscription' ? ' · Account connection (ACP)' : ' · API provider');
      const result = document.createElement('div'); result.setAttribute('role', 'status');
      const actions = [['list', 'List models'], ['test', 'Test connection']];
      if (p.editable) actions.push(['edit', 'Edit']);  // the server says which rows are Canvas connections; ids are opaque here
      const buttons = actions.map(([action, label]) => {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = label;
        button.dataset.action = action;
        button.onclick = () => rowAction(action, p, result);
        return button;
      });
      const login = p.login && typeof p.login === 'object' ? loginLine(p.login) : null;
      item.append(title, ...(login ? [login] : []), ...buttons, result);
      return item;
    }
    async function rowAction(action, p, result) {
      if (busy) return;
      if (action === 'edit') { showEditor(p); return; }
      lock(true); result.replaceChildren(); message(`Checking ${p.name}…`);
      try {
        let data;
        if (action === 'list') {
          data = {ok: true, ...await providerModels(p)};
        } else {
          modelCache.delete(cacheKey(p));
          data = await testProvider({provider: p.id});
          if (data.ok) modelCache.set(cacheKey(p), Promise.resolve({models: data.models}));
        }
        if (disposed) return;
        if (!data.ok) { result.textContent = data.message; message(`${p.name}: ${data.message}`); return; }
        if (action === 'list') {
          result.textContent = `${data.models.length} models available. Use Test connection to refresh.`;
          const modelsList = document.createElement('ul'); modelsList.setAttribute('data-model-list', '');
          for (const model of data.models) { const row = document.createElement('li'); row.textContent = model.id; modelsList.append(row); }
          result.append(modelsList);
          message(`${p.name}: models loaded.`);
        } else {
          result.textContent = `Connected. ${data.models.length} models available. No inference request sent.`;
          message(`${p.name}: connection check passed.`);
        }
      } catch { if (!disposed) result.textContent = UNAVAILABLE; message(UNAVAILABLE); }
      finally { if (!disposed) lock(false); }
    }
    // The provider editor's whole state is `editingProvider`: the row being edited, or null to add
    // a provider. showEditor() sets it and renders every part of the editor from it.
    function showEditor(provider) {
      editingProvider = provider;
      const editing = provider !== null, token = add.elements.api_key;
      add.reset();
      if (editing) { add.elements.display_name.value = provider.name; add.elements.base_url.value = provider.url || ''; }
      token.required = !editing; token.setCustomValidity('');
      token.placeholder = editing ? 'Leave blank to keep the current token' : '';
      add.querySelector('[type="submit"]').textContent = editing ? 'Save provider' : 'Add provider';
      root.querySelector('[data-cancel-edit]').hidden = !editing;
      root.querySelector('[data-new-result]').textContent = editing ? 'Changes are tested before saving. A blank token keeps the current token.' : '';
      const editor = root.querySelector('[data-provider-editor]');
      editor.querySelector('summary').textContent = editing ? 'Edit API provider' : 'Add API provider';
      if (editing) { editor.open = true; editor.scrollIntoView({block: 'nearest'}); }
    }
    root.querySelector('[data-cancel-edit]').onclick = () => { if (!busy) showEditor(null); };
    // A token of spaces only would pass "required" and then be trimmed away: in add mode the
    // test would go out without a token, and in edit mode it would quietly keep the saved one.
    function tokenProblem() {
      const raw = add.elements.api_key.value;
      if (!raw || raw.trim()) return '';
      return editingProvider ? 'The token is only spaces. Clear the field to keep the current token.'
        : 'Enter the API token. Spaces alone are not a token.';
    }
    add.elements.api_key.addEventListener('input', () => add.elements.api_key.setCustomValidity(''));
    async function checkNewProvider(save) {
      if (busy) return;
      add.elements.api_key.setCustomValidity(tokenProblem());
      if (!add.reportValidity()) return;
      const body = {display_name: add.elements.display_name.value.trim(), base_url: add.elements.base_url.value.trim(), api_key: add.elements.api_key.value.trim(), provider: 'custom'};
      const feedback = root.querySelector('[data-new-result]');
      lock(true); message('Testing provider authentication and model discovery…'); feedback.textContent = '';
      try {
        const probe = {base_url: body.base_url};
        if (editingProvider) probe.provider = editingProvider.id;
        if (body.api_key) probe.api_key = body.api_key;
        const checked = await testProvider(probe);
        if (disposed) return;
        if (!checked.ok) { feedback.textContent = checked.message + ' Provider was not saved.'; message(feedback.textContent); return; }
        if (!save) { feedback.textContent = `Connection check passed: ${checked.models.length} models. Nothing saved; no inference request sent.`; message(feedback.textContent); return; }
        message('Connection check passed. Saving provider…');
        let created = null;
        if (editingProvider) {
          const update = {display_name: body.display_name, base_url: body.base_url};
          if (body.api_key) update.api_key = body.api_key;
          await request('/api/llm/provider-connections/' + encodeURIComponent(editingProvider.connection_id), 'PATCH', update);
          modelCache.set(cacheKey(editingProvider), Promise.resolve({models: checked.models}));
        } else {
          created = await request('/api/llm/provider-connections', 'POST', body);
        }
        if (disposed) return;
        const pending = hasChanges() ? currentSelection() : null;
        showEditor(null); await load(false, pending);
        // a new connection's row (and so its cache key) is known only once the inventory lists it
        const added = created && providers.find(provider => provider.connection_id === created.id);
        if (added) modelCache.set(cacheKey(added), Promise.resolve({models: checked.models}));
        feedback.textContent = 'Provider tested and saved in Canvas.' + (pending ? ' Your unsaved reviewer changes are kept; save them when ready.' : '');
        message(feedback.textContent);
      } catch { if (!disposed) { feedback.textContent = 'Could not complete the provider check or save. Reload to check saved connections before retrying.'; message(feedback.textContent); } }
      finally { body.api_key = ''; if (!disposed) lock(false); }
    }
    add.onsubmit = event => { event.preventDefault(); checkNewProvider(true); };
    root.querySelector('[data-test-new]').onclick = () => checkNewProvider(false);
    root.querySelector('[data-reload]').onclick = () => load(true);
    root.querySelector('[data-revert]').onclick = () => {
      if (busy || !savedControls) return;
      for (const saved of savedControls) {
        const control = form.elements[saved.name];
        control.replaceChildren(...saved.options.map(option => {
          const restored = new Option(option.text, option.value);
          Object.assign(restored.dataset, option.data || {});  // a model's efforts, an unavailable effort's mark
          return restored;
        }));
        control.value = saved.value;
      }
      lock(false);
      message('Unsaved changes discarded. Restored your last loaded or saved settings.');
    };
    load();
    return () => { disposed = true; clearInterval(progressTimer); clearInterval(statusTimer); themeObserver.disconnect(); systemTheme.removeEventListener("change", syncTheme); add.reset(); root.remove(); };
  });
}
