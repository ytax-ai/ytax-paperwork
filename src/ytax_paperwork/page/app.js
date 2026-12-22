/*
 * Copyright (c) 2026 TRIPLE J AI LLC
 * SPDX-License-Identifier: AGPL-3.0-only
 * Contains original software from the ytax project.
 * See LICENSING.md and legal/ADDITIONAL-TERMS.md at the root of this distribution.
 */
(function () {
  "use strict";

  var token = new URLSearchParams(location.search).get("t") || "";
  var view = null;

  function el(id) { return document.getElementById(id); }

  function node(tag, content, cls) {
    var n = document.createElement(tag);
    if (content != null) { n.textContent = String(content); }
    if (cls) { n.className = cls; }
    return n;
  }

  function each(selector, fn) { Array.prototype.forEach.call(document.querySelectorAll(selector), fn); }

  // a request that never reached ytax-paperwork: this tab is from a run that has ended
  var unreached = "ytax-paperwork did not answer this page. This page may be from a ytax-paperwork that " +
    "has stopped, or another ytax-paperwork, or an earlier one, may still be running. Close every " +
    "ytax-paperwork window (or press Ctrl+C where each runs), start ytax-paperwork once, and open the " +
    "address it then prints.";

  function call(method, route, body) {
    var options = {method: method, headers: {"X-Token": token}};
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    return fetch(route, options).catch(function () { throw {error: unreached}; }).then(function (r) {
      return r.json().then(function (data) {
        if (!r.ok) { throw data; }
        return data;
      });
    });
  }

  function show(id, message) {
    var box = el(id);
    box.textContent = message || "";
    box.hidden = !message;
  }

  // --- the steps, as tabs ------------------------------------------------------------------
  var shownTab = 1, shownSub = "a";

  function showSub(x) {
    shownSub = x;
    each("#rules-step .subpanel", function (p) { p.hidden = p.getAttribute("data-sub") !== x; });
    each("#rules-group .subtab", function (b) {
      if (b.getAttribute("data-sub") === x) { b.setAttribute("aria-current", "step"); }
      else { b.removeAttribute("aria-current"); }
    });
  }

  function showTab(n) {
    shownTab = n;
    el("rules-group").classList.toggle("open", n === 3);
    each(".panel[data-tab]", function (p) { p.hidden = p.getAttribute("data-tab") !== String(n); });
    each("#tabs .tab", function (b) {
      if (b.getAttribute("data-go") === String(n)) { b.setAttribute("aria-current", "step"); }
      else { b.removeAttribute("aria-current"); }
    });
  }

  // the step that waits: a folder, then originals, then something to hide, then the copies
  function waitingOn(v) {
    if (!v || !v.folder) { return 1; }
    if (!v.originals.length) { return 2; }
    if (v.review) {
      var pending = v.originals.some(function (file) {
        var entry = v.review[file.name];
        return !entry || !entry.sha256 || entry.items.some(function (item) { return !item.action; });
      });
      return pending ? 3 : (v.copies ? 5 : 4);
    }
    var r = v.rules;
    if (!(r.literals.length || r.patterns.length || r.labels.length)) { return 3; }
    return v.copies ? 5 : 4;
  }

  function markTabs(v) {
    var now = waitingOn(v);
    each("#tabs .tab", function (b) {
      var n = parseInt(b.getAttribute("data-go"), 10);
      b.disabled = !(v && v.folder) && n > 1;
      b.setAttribute("data-state", n === now ? "now" : n < now ? "done" : "later");
    });
    each("#rules-group .subtab", function (b) { b.disabled = !(v && v.folder); });
    each(".steps-nav [data-go]", function (b) {
      if (b.getAttribute("data-go") !== "1") { b.disabled = !(v && v.folder); }
    });
  }

  // While Find, Make or Markdown runs, another step would show the folder half-changed: going
  // there waits until it is stopped or done.
  var JOB_TAB = {find: 3, detect: 3, make: 4, markdown: 5};
  var JOB_WORDS = {find: "reading your originals for more to hide", detect: "finding private information",
                   make: "redacting the files",
                   markdown: "making Markdown"};
  var guardedTab = null;

  function goTab(n) {
    if (running(view) && JOB_TAB[view.job.what] !== n) {
      guardedTab = n;
      el("job-guard-said").textContent = "ytax-paperwork is still " + JOB_WORDS[view.job.what] + " (step " +
        JOB_TAB[view.job.what] + "). Wait for it to finish, or stop it, before going to step " + n + ".";
      el("job-guard-stop").textContent = "Stop it and go to step " + n;
      el("job-guard").hidden = false;
      return;
    }
    el("job-guard").hidden = true;
    showTab(n);
    window.scrollTo(0, 0);
  }

  el("job-guard-stay").addEventListener("click", function () { el("job-guard").hidden = true; guardedTab = null; });
  el("job-guard-stop").addEventListener("click", function () {
    var n = guardedTab;
    call("POST", "/api/job/stop", {}).then(function (v) {
      render(v);
      el("job-guard").hidden = true;
      guardedTab = null;
      if (n) { showTab(n); window.scrollTo(0, 0); }
    });
  });
  each("[data-go]", function (b) {
    b.addEventListener("click", function () { goTab(parseInt(b.getAttribute("data-go"), 10)); });
  });
  each("[data-sub], [data-sub-go]", function (b) {
    if (b.classList.contains("subpanel")) { return; }
    b.addEventListener("click", function () {
      if (running(view) && JOB_TAB[view.job.what] !== 3) { goTab(3); return; }
      showSub(b.getAttribute("data-sub") || b.getAttribute("data-sub-go"));
      showTab(3);
      if (b.hasAttribute("data-sub-go")) { window.scrollTo(0, 0); }
    });
  });

  // --- the long steps: Find, Make, Markdown run beside the page, with a bar and Stop -------
  var JOB_BOX = {find: "find-job", detect: "detect-job", make: "make-job", markdown: "markdown-job"};
  var JOB_NOTE = {find: "suggest-note", detect: "detect-note", make: "redact-note", markdown: "markdown-note"};
  var JOB_ERROR = {find: "rules-error", detect: "review-error", make: "redact-error", markdown: "markdown-error"};
  var JOB_DOING = {find: "Reading your originals", detect: "Finding private information",
                   make: "Redacting the files", markdown: "Making Markdown"};
  var polling = null;

  function running(v) { return !!(v && v.job && v.job.status === "running"); }

  function startJob(route, body) {
    var what = {"/api/suggest": "find", "/api/detect": "detect", "/api/redact": "make"}[route] || "markdown";
    show(JOB_ERROR[what], "");
    el(JOB_NOTE[what]).textContent = "";
    return call("POST", route, body).then(function (v) { render(v); watch(); })
      .catch(function (e) { show(JOB_ERROR[what], e.error || "That could not be started."); });
  }

  function watch() {
    if (polling) { return; }
    polling = setInterval(function () {
      call("GET", "/api/state").then(function (v) {
        render(v);
        if (!running(v)) { clearInterval(polling); polling = null; }
      });
    }, 700);
  }

  // how far into one file a redaction is, 0 to 1, by its stage and page (redact.STAGES); each
  // stage's share is about the time it took on a long return
  var STAGE_SHARE = [["reading its pages", 0, 0.2], ["finding what to hide", 0.2, 0.5],
                     ["hiding", 0.5, 0.6], ["saving the copy", 0.6, 0.65], ["checking the copy", 0.65, 1]];
  function withinFile(job) {
    for (var i = 0; i < STAGE_SHARE.length; i++) {
      var s = STAGE_SHARE[i];
      if (s[0] === job.stage) { return s[1] + (s[2] - s[1]) * (job.pages ? job.page / job.pages : 0); }
    }
    return 0;
  }

  function showJob(v) {
    var job = v.job;
    Object.keys(JOB_BOX).forEach(function (what) {
      var box = el(JOB_BOX[what]);
      var on = !!job && job.what === what && job.status === "running";
      box.hidden = !on;
      if (!on) { return; }
      box.querySelector("progress").value = job.of ? (job.done + withinFile(job)) / job.of : 0;
      box.querySelector(".job-said").textContent = JOB_DOING[what] + (job.of ? ": " + (job.done + 1) +
        " of " + job.of + ", " + job.file : "…") + (job.stage ? ": " + job.stage +
        (job.pages ? ", page " + (job.page + 1) + " of " + job.pages : "") : "") +
        (job.stopping ? ". Stopping at the next page…" : "") +
        (what === "make" ? "" : " (a scan takes a while)");
    });
    // nothing else can start or change while one runs
    each(".panel button:not(.job-stop):not(.action-info):not([data-go]):not([data-sub-go]), .panel input:not(.is-covered)", function (b) {
      if (!b.closest("#review-panel") && !b.matches("[data-suggestion-preview]")) { b.disabled = running(v); }
    });
    showTickAll();
    if (!running(v)) { el("job-guard").hidden = true; }
    if (!job || job.status === "running") { return; }
    var note = el(JOB_NOTE[job.what]);
    if (job.status === "stopped") { note.textContent = stoppedAt(job); }
    else if (job.status === "failed") { note.textContent = ""; show(JOB_ERROR[job.what], job.error); }
    else if (job.what === "find") {
      note.textContent = (v.suggestions.length ? v.suggestions.length + " found." : "Nothing more found.") +
        (v.not_read.length ? " Not read: " + v.not_read.join(", ") + "." : "");
    } else if (job.what === "detect") {
      var pending = reviewItems(v).filter(function (item) { return !item.action; }).length;
      note.textContent = pending ? pending + " places or fields to review." : "Review is up to date.";
    } else if (job.what === "make") {
      var notCopied = v.report.length - v.copies;
      var stillIn = v.report.filter(function (f) { return f.still_matching && f.still_matching.length; }).length;
      var structIn = v.report.filter(function (f) { return f.in_structure && f.in_structure.length; }).length;
      var picturesIn = v.report.filter(function (f) {
        return (f.pictures_left || []).some(function (x) { return !x.blank; });
      }).length;
      note.textContent = (v.copies - v.copied_over) + " of " + v.report.length + " redacted." +
        (stillIn ? " In " + stillIn + " of them a rule still matches text on a page: the table below names the pages." : "") +
        (structIn ? " In " + structIn + " of them one of your strings is still in the file's structure, on no " +
          "page's text: the table below names the pages." : "") +
        (picturesIn ? " In " + picturesIn + " of them a picture could not be taken out: the table below says where." : "") +
        (v.copied_over ? " " + v.copied_over + " copied over unchanged: nothing in them is hidden." : "") +
        (notCopied ? " " + notCopied + " not copied: the table below says why." : "");
      note.className = v.copied_over || notCopied || stillIn || structIn ? "note warn" : "note";
    } else if (v.markdown) {
      note.textContent = v.markdown.runs.map(function (run) {
        return run.files.filter(function (f) { return f.md; }).length + " written into " + run.out;
      }).join("; ") + ".";
    }
  }

  // where a run stopped: the file, its stage and page; a copy being made is not written
  function stoppedAt(job) {
    if (job.what !== "make" || !job.file) { return "Stopped."; }
    return "Stopped at " + job.file + (job.stage ? ", " + job.stage +
      (job.pages ? ", page " + (job.page + 1) + " of " + job.pages : "") : "") +
      ". Its copy is not written; the copies written before it are kept.";
  }

  each(".job-stop", function (b) {
    b.addEventListener("click", function () { call("POST", "/api/job/stop", {}).then(render); });
  });
  window.addEventListener("beforeunload", function (e) {
    if (running(view)) { e.preventDefault(); e.returnValue = ""; }
  });

  // --- 1. the folder ---------------------------------------------------------------------
  function useFolder() {
    if (savingReview) { return; }
    show("folder-error", "");
    call("POST", "/api/folder", {path: el("folder").value}).then(function (v) {
      el("review-file").value = "";
      render(v);
      goTab(v.originals.length ? 3 : 2);
    }).catch(function (e) { show("folder-error", e.error || unreached); });
  }

  el("use-folder").addEventListener("click", useFolder);
  el("folder").addEventListener("keydown", function (e) { if (e.key === "Enter") { useFolder(); } });
  el("browse").addEventListener("click", function () {
    show("folder-error", "");
    call("POST", "/api/folder/pick", {}).then(function (r) {
      if (r.path) { el("folder").value = r.path; useFolder(); }
    }).catch(function (e) {
      show("folder-error", e.unavailable ? "No folder window can be opened from here: type the folder instead."
                                         : (e.error || "The folder window could not be opened."));
    });
  });

  // --- 3. the rules ----------------------------------------------------------------------
  function saveRules(change) {
    show("rules-error", "");
    return call("POST", "/api/rules", Object.assign({patch: true}, change)).then(render)
      .catch(function (e) { show("rules-error", e.error || "Those rules could not be saved."); throw e; });
  }

  function adder(input, button, key) {
    function add() {
      var value = el(input).value.trim();
      if (!value) { return; }
      saveRules(obj(key, view.rules[key].concat([value]))).then(function () { el(input).value = ""; })
        .catch(function () {});
    }
    el(button).addEventListener("click", add);
    return add;
  }

  function obj(k, v) { var o = {}; o[k] = v; return o; }
  function without(list, value) { return list.filter(function (x) { return x !== value; }); }
  function same(a, b) { return a.toLowerCase() === b.toLowerCase(); }

  // one box for a string or a regular expression: Enter adds it as a string
  var addString = adder("new-own", "add-literal", "literals");
  adder("new-own", "add-pattern", "patterns");
  el("new-own").addEventListener("keydown", function (e) { if (e.key === "Enter") { addString(); } });
  var addLabel = adder("new-label", "add-label", "labels");
  el("new-label").addEventListener("keydown", function (e) { if (e.key === "Enter") { addLabel(); } });

  var nameFolder = null, savingNames = false;
  var nameResults = el("name-results");

  function nameVariants(given, family) {
    var parts = given.split(" ");
    var initial = function (part) {
      var letter = part.match(/\p{L}\p{M}*/u);
      return letter ? letter[0] + "." : part;
    };
    var first = parts[0], short = initial(first);
    var givenForms = new Set([given, first + " " + parts.slice(1).map(initial).join(" "), first, short,
                              short.replace(/\.$/, "")].map(function (form) { return form.trim(); }));
    var names = [];
    givenForms.forEach(function (form) {
      names.push(form + " " + family, family + ", " + form);
      if (form === given) { names.push(family + " " + form); }
    });
    return Array.from(new Set(names));
  }

  function nameInputs() { return Array.from(nameResults.querySelectorAll("input")); }

  function updateNamePicker(v) {
    if (nameFolder !== v.folder) {
      nameFolder = v.folder;
      el("name-variations-form").reset();
      nameResults.replaceChildren();
      el("name-choices").hidden = true;
      el("name-note").textContent = "";
    }
    var idle = !savingNames && !running(v);
    var literals = v.rules.literals;
    nameInputs().forEach(function (box) {
      var saved = literals.some(function (value) { return same(value, box.value); });
      box.disabled = !idle || saved;
      if (saved) { box.checked = true; }
    });
    el("name-add").disabled = !idle || !nameInputs().some(function (box) { return box.checked && !box.disabled; });
  }

  el("name-variations-form").addEventListener("input", function () {
    nameResults.replaceChildren();
    el("name-choices").hidden = true;
    el("name-note").textContent = "";
  });
  el("name-variations-form").addEventListener("submit", function (event) {
    event.preventDefault();
    var given = el("name-given").value.trim().replace(/\s+/g, " ").normalize();
    var family = el("name-family").value.trim().replace(/\s+/g, " ").normalize();
    if (!/\p{L}/u.test(given) || !/\p{L}/u.test(family)) {
      el("name-note").textContent = "Enter the given and family names.";
      return;
    }
    nameResults.replaceChildren();
    nameVariants(given, family).forEach(function (value, index) {
      var row = node("li"), label = node("label"), box = node("input");
      box.type = "checkbox";
      box.value = value;
      box.checked = index === 0;
      label.appendChild(box);
      label.appendChild(document.createTextNode(value));
      row.appendChild(label);
      nameResults.appendChild(row);
    });
    el("name-note").textContent = "Select the forms you want to hide.";
    el("name-choices").hidden = false;
    updateNamePicker(view);
  });
  nameResults.addEventListener("change", function () { updateNamePicker(view); });
  el("name-add").addEventListener("click", function () {
    var selected = nameInputs().filter(function (box) { return box.checked && !box.disabled; })
      .map(function (box) { return box.value; });
    if (!selected.length) { return; }
    var folder = view.folder;
    savingNames = true;
    updateNamePicker(view);
    saveRules({literals: view.rules.literals.concat(selected)}).then(function () {
      if (view.folder === folder) { el("name-note").textContent = "Selected names added to your strings."; }
    }).catch(function () {}).finally(function () {
      savingNames = false;
      updateNamePicker(view);
    });
  });

  function removable(list, value, key, shown) {
    var item = node("li");
    item.appendChild(node("span", shown || value));
    var drop = node("button", "Remove", "quiet");
    drop.type = "button";
    drop.addEventListener("click", function () { saveRules(obj(key, without(view.rules[key], value))).catch(function () {}); });
    item.appendChild(drop);
    list.appendChild(item);
  }

  function tickRule(list, on, name, example, toggle) {
    var item = node("li");
    var label = node("label");
    var box = node("input");
    box.type = "checkbox";
    box.checked = on;
    box.addEventListener("change", function () { toggle(box.checked); });
    label.appendChild(box);
    var said = node("span");
    said.appendChild(node("span", name, "rule-name"));
    if (example) { said.appendChild(node("span", " " + example, "example")); }
    label.appendChild(said);
    item.appendChild(label);
    list.appendChild(item);
  }

  function renderRules(v) {
    var r = v.rules, lib = v.library;
    var own = el("own-rules");
    own.textContent = "";
    r.literals.forEach(function (x) { removable(own, x, "literals", "String: " + x); });
    // a string a label or pattern finds, unticked in Find more to hide: left printed
    (r.keep || []).forEach(function (x) { removable(own, x, "keep", "Not hidden: " + x); });
    r.patterns.filter(function (x) {
      return !lib.patterns.some(function (p) { return p.regex === x; });
    }).forEach(function (x) { removable(own, x, "patterns", "Regular expression: " + x); });
    if (!own.children.length) { own.appendChild(node("li", "Nothing yet.", "held")); }

    var labels = el("labels");
    labels.textContent = "";
    lib.labels.forEach(function (lab) {
      var on = r.labels.some(function (x) { return same(x, lab.name); });
      tickRule(labels, on, lab.name, "", function (tick) {
        saveRules({labels: tick ? r.labels.concat([lab.name])
                                : r.labels.filter(function (x) { return !same(x, lab.name); })}).catch(function () {});
      });
    });
    r.labels.filter(function (x) {
      return !lib.labels.some(function (lab) { return same(x, lab.name); });
    }).forEach(function (x) { removable(labels, x, "labels", "Your label: " + x); });

    var patterns = el("patterns");
    patterns.textContent = "";
    lib.patterns.forEach(function (p) {
      tickRule(patterns, r.patterns.indexOf(p.regex) >= 0, p.name, "(" + p.example + ")", function (tick) {
        saveRules({patterns: tick ? r.patterns.concat([p.regex]) : without(r.patterns, p.regex)}).catch(function () {});
      });
    });

    showAll(el("labels-all"), lib.labels.filter(function (lab) {
      return r.labels.some(function (x) { return same(x, lab.name); });
    }).length, lib.labels.length);
    showAll(el("patterns-all"), lib.patterns.filter(function (p) { return r.patterns.indexOf(p.regex) >= 0; }).length,
            lib.patterns.length);
  }

  function showAll(all, ticked, of) {
    all.disabled = !of;
    all.checked = !!of && ticked === of;
    all.indeterminate = ticked > 0 && ticked < of;
  }

  // Select all: every label or pattern of the list on, or every one off; one's own are kept either way
  el("labels-all").addEventListener("change", function () {
    var names = view.library.labels.map(function (lab) { return lab.name; });
    var own = view.rules.labels.filter(function (x) { return !names.some(function (n) { return same(x, n); }); });
    saveRules({labels: el("labels-all").checked ? own.concat(names) : own}).catch(function () {});
  });
  el("patterns-all").addEventListener("change", function () {
    var regexes = view.library.patterns.map(function (p) { return p.regex; });
    var own = view.rules.patterns.filter(function (x) { return regexes.indexOf(x) < 0; });
    saveRules({patterns: el("patterns-all").checked ? own.concat(regexes) : own}).catch(function () {});
  });

  // what each kind of rule is, on this step only
  el("rules-help").addEventListener("click", function () { el("help-dialog").showModal(); });
  el("help-close").addEventListener("click", function () { el("help-dialog").close(); });

  // --- 3b. what Find found, one group per rule that found it ------------------------------
  el("suggest").addEventListener("click", function () { startJob("/api/suggest", {}); });
  el("detect").addEventListener("click", function () { startJob("/api/detect", {}); });

  // what the person ticked, by value: kept through every redraw and through Add, so adding
  // never changes the selection
  var ticks = {};

  // `c` is how the rules treat the value (the page server's `cover`): `covered` (hidden when the
  // copies are made), `by_string` (one of your strings), `by_rule` (a label or a pattern finds it),
  // `kept` (a rule finds it and you unticked it: left printed)
  function tickBox(c) {
    var box = node("input");
    box.type = "checkbox";
    box.value = c.value;
    if (!Object.prototype.hasOwnProperty.call(ticks, c.value)) { ticks[c.value] = !c.covered && !c.kept; }
    if (c.covered || c.kept) {
      // in your rules either way: a tick here changes the rules, not the selection
      box.checked = c.covered;
      box.classList.add(c.covered ? "is-covered" : "is-kept");
    } else {
      box.checked = ticks[c.value];
    }
    box.addEventListener("change", function () {
      if (!box.classList.contains("is-covered") && !box.classList.contains("is-kept")) { ticks[c.value] = box.checked; }
    });
    return box;
  }

  // Ticking or unticking values the rules know (a name and its variations together): unticked,
  // one of your strings is taken out and one a label or pattern finds is kept printed; ticked
  // again, a kept one is hidden again. A value the rules do not know is only selected or not.
  var takenOut = {};          // values unticked that were only one of your strings

  function changeRules(items, on) {
    var r = view.rules, literals = r.literals.slice(), keep = (r.keep || []).slice();
    var changed = false;
    items.forEach(function (c) {
      if (!on && c.covered) {
        if (c.by_string) {
          literals = literals.filter(function (x) { return !same(x, c.value); });
          if (!c.by_rule) { takenOut[c.value.toLowerCase()] = true; }
          changed = true;
        }
        if (c.by_rule && !keep.some(function (x) { return same(x, c.value); })) { keep.push(c.value); changed = true; }
      } else if (on && c.kept) {
        keep = keep.filter(function (x) { return !same(x, c.value); }); changed = true;
      } else if (!c.covered && !c.kept) {
        ticks[c.value] = on;
      }
    });
    if (changed) { saveRules({literals: literals, keep: keep}).catch(function () {}); }
    else { shownSuggestions = null; renderSuggestions(view); }
  }

  // the boxes a mass tick reaches: what is only selected, never what is in your rules
  function boxesIn(root) {
    return Array.prototype.filter.call(root.querySelectorAll("input.pick-one"), function (b) {
      return !b.disabled && !b.classList.contains("is-covered") && !b.classList.contains("is-kept");
    });
  }

  function showTicks(all, boxes) {
    var ticked = boxes.filter(function (b) { return b.checked; }).length;
    all.disabled = !boxes.length || running(view);
    all.checked = !!boxes.length && ticked === boxes.length;
    all.indeterminate = ticked > 0 && ticked < boxes.length;
  }

  function showTickAll() {
    showTicks(el("tick-all"), boxesIn(el("suggestion-rows")));
    each("#suggestion-rows tr.group", function (head) {
      showTicks(head.querySelector("input.pick-group"), boxesIn(el("suggestion-rows")).filter(function (b) {
        return b.getAttribute("data-group") === head.getAttribute("data-group");
      }));
    });
  }

  function setTicks(boxes, on) {
    boxes.forEach(function (b) { b.checked = on; ticks[b.value] = on; });
    showTickAll();
  }

  el("tick-all").addEventListener("change", function () {
    setTicks(boxesIn(el("suggestion-rows")), el("tick-all").checked);
  });
  el("suggestion-rows").addEventListener("change", function (e) {
    if (e.target.classList.contains("pick-group")) {
      var group = e.target.getAttribute("data-group");
      setTicks(boxesIn(el("suggestion-rows")).filter(function (b) { return b.getAttribute("data-group") === group; }),
               e.target.checked);
    } else { showTickAll(); }
  });

  function ruleOf(id, lib) {
    var kind = id.split(":")[0], key = id.slice(kind.length + 1);
    if (kind === "pattern") {
      var p = lib.patterns.filter(function (x) { return x.id === key; })[0];
      return p && {title: "Shaped like: " + p.name + " (" + p.example + ")", key: "patterns", value: p.regex,
                   add: "Hide everything of this shape"};
    }
    var lab = lib.labels.filter(function (x) { return x.id === key; })[0];
    return lab && {title: "Printed for a “" + lab.name + "” label", key: "labels", value: lab.name,
                   add: "Hide everything printed for this label"};
  }

  function groupHead(id, members, v) {
    var rule = ruleOf(id, v.library) || {title: "Found another way"};
    var row = node("tr", null, "group");
    row.setAttribute("data-group", id);
    var tick = node("th", null, "pick");
    var all = node("input", null, "pick-group");
    all.type = "checkbox";
    all.setAttribute("data-group", id);
    all.setAttribute("aria-label", "Tick or untick every suggestion in this group");
    tick.appendChild(all);
    row.appendChild(tick);
    var cell = node("th");
    cell.colSpan = 3;
    var head = node("div", null, "group-head");
    head.appendChild(node("span", rule.title));
    head.appendChild(node("span", members.length + " found", "count"));
    if (rule.key) {
      var on = rule.key === "labels"
        ? v.rules.labels.some(function (x) { return same(x, rule.value); })
        : v.rules.patterns.indexOf(rule.value) >= 0;
      if (on) {
        // ticked: hidden by this rule; unticked, the rule is taken out of your rules
        var inRules = node("label", null, "rule-on");
        var onBox = node("input");
        onBox.type = "checkbox";
        onBox.checked = true;
        onBox.setAttribute("aria-label", "In your rules: untick to take this rule out");
        onBox.addEventListener("change", function () {
          saveRules(obj(rule.key, rule.key === "labels"
            ? v.rules.labels.filter(function (x) { return !same(x, rule.value); })
            : without(v.rules.patterns, rule.value))).catch(function () {});
        });
        inRules.appendChild(onBox);
        inRules.appendChild(document.createTextNode(" In your rules"));
        head.appendChild(inRules);
      } else {
        var add = node("button", rule.add, "quiet");
        add.type = "button";
        add.addEventListener("click", function () {
          saveRules(obj(rule.key, v.rules[rule.key].concat([rule.value]))).catch(function () {});
        });
        head.appendChild(add);
      }
    }
    cell.appendChild(head);
    row.appendChild(cell);
    return row;
  }

  var shownSuggestions = null;

  function renderSuggestions(v) {
    // drawn again only when the list or the rules change, so a refresh keeps the page as it was
    var list = v.suggestions;
    var key = JSON.stringify([list, v.rules, running(v)]);
    if (key === shownSuggestions) { return; }
    shownSuggestions = key;
    var rows = el("suggestion-rows");
    rows.textContent = "";
    el("suggestions").hidden = !list.length;
    var order = v.library.labels.map(function (x) { return "label:" + x.id; })
      .concat(v.library.patterns.map(function (x) { return "pattern:" + x.id; }));
    var groups = {};
    list.forEach(function (s) { (groups[s.rule || ""] = groups[s.rule || ""] || []).push(s); });
    Object.keys(groups).sort(function (a, b) {
      var i = order.indexOf(a), j = order.indexOf(b);
      return (i < 0 ? 999 : i) - (j < 0 ? 999 : j);
    }).forEach(function (id) {
      rows.appendChild(groupHead(id, groups[id], v));
      groups[id].forEach(function (s) {
        var row = node("tr", null, s.covered ? "is-hidden" : "");
        var tick = node("td", null, "pick");
        var box = tickBox(s);
        box.classList.add("pick-one");
        box.setAttribute("data-group", id);
        box.setAttribute("aria-label", "Hide " + s.value);
        // the name and its variations go together
        box.addEventListener("change", function () { changeRules([s].concat(s.variants), box.checked); });
        tick.appendChild(box);
        row.appendChild(tick);
        var cell = node("td");
        cell.appendChild(node("span", s.value));
        if (s.covered) {
          cell.appendChild(node("span", "Hidden by your rules when the files are redacted. Untick it to leave it printed.",
                                "covered"));
        } else if (s.kept) {
          cell.appendChild(node("span", "Left printed: you unticked it. Tick it to hide it again.", "covered kept"));
        } else if (takenOut[s.value.toLowerCase()]) {
          cell.appendChild(node("span", "Taken out of your strings. Tick it and add it to hide it again.", "covered kept"));
        }
        s.variants.forEach(function (x) {
          var line = node("label", null, "variant");
          var vbox = tickBox(x);
          vbox.classList.add("pick-one");
          vbox.setAttribute("data-group", id);
          vbox.addEventListener("change", function () { changeRules([x], vbox.checked); });
          line.appendChild(vbox);
          line.appendChild(document.createTextNode("also as " + x.value +
            (x.covered ? " (in your rules)" : x.kept ? " (left printed)" : "")));
          cell.appendChild(line);
        });
        row.appendChild(cell);
        row.appendChild(node("td", s.kind + (s.whose ? ", " + s.whose : "")));
        var whereFound = node("td", s.files.join(", ") + " — " + s.caption);
        var places = s.places || [];
        whereFound.appendChild(reviewButton("Preview", function () { openSuggestion(places, 0); }));
        whereFound.lastChild.disabled = !places.length || running(v);
        whereFound.lastChild.dataset.suggestionPreview = "";
        row.appendChild(whereFound);
        rows.appendChild(row);
      });
    });
    showTickAll();
  }

  el("add-ticked").addEventListener("click", function () {
    var ticked = boxesIn(el("suggestion-rows")).filter(function (b) { return b.checked; })
      .map(function (b) { return b.value; });
    if (!ticked.length) { el("added-note").textContent = "Nothing ticked to add."; return; }
    saveRules({literals: view.rules.literals.concat(ticked)}).then(function () {
      el("added-note").textContent = ticked.length + " added to your strings.";
    }).catch(function () {});
  });

  function reviewItems(v) {
    return Object.values(v.review || {}).flatMap(function (file) { return file.items; });
  }

  function reviewAction(route, data, errorId) {
    show(errorId, "");
    return call("POST", "/api/review/" + route, data).then(render)
      .catch(function (error) { show(errorId, error.error || "The review could not be saved."); });
  }

  var savingReview = false;

  function reviewChecked(item) {
    return item.action === "hide" || (!item.action && !item.boxes.length);
  }

  function decide(items, checked) {
    var ids = items.filter(function (item) {
      return checked ? item.action !== "hide" && (item.boxes.length || item.action === "keep")
        : item.action !== "keep";
    }).map(function (item) { return item.id; });
    if (!ids.length || savingReview) { return; }
    savingReview = true;
    each("#review-panel input, #review-panel button, #redact, #detect", function (control) {
      control.disabled = true;
    });
    showAgain();
    reviewAction("decision", {ids: ids, action: checked ? "hide" : "keep"}, "review-error").finally(function () {
      savingReview = false;
      shownReview = null;
      renderReview(view);
      showAgain();
    });
  }

  function reviewButton(text, click) {
    var button = node("button", text, "quiet");
    button.type = "button";
    button.addEventListener("click", click);
    return button;
  }

  function shownReviewItems(v) {
    var file = el("review-file").value;
    return !file ? reviewItems(v) : (v.review[file] || {items: []}).items;
  }

  function showDocumentReview(file) {
    el("review-file").value = file;
    renderReview(view);
  }

  function describeReviewRules(v) {
    var used = v.review_rules;
    if (!used) { return "Find uses the strings, labels, and patterns in Your rules."; }
    var parts = [];
    if (used.literals) {
      parts.push(used.literals + (used.literals === 1 ? " string" : " strings"));
    }
    if (used.labels.length) { parts.push("labels (" + used.labels.join(", ") + ")"); }
    var named = v.library.patterns.filter(function (p) { return used.patterns.includes(p.regex); });
    if (named.length) { parts.push("patterns (" + named.map(function (p) { return p.name; }).join(", ") + ")"); }
    var own = used.patterns.length - named.length;
    if (own) { parts.push(own + (own === 1 ? " custom pattern" : " custom patterns")); }
    return parts.length ? "Last Find used " + parts.join(", ") + "." : "Last Find ran with no search rules.";
  }

  function reviewGroups(items) {
    var groups = new Map();
    items.forEach(function (item) {
      var key = item.group_id ? JSON.stringify([item.file, item.kind, item.group_id]) : item.id;
      if (!groups.has(key)) { groups.set(key, []); }
      groups.get(key).push(item);
    });
    return groups;
  }

  function reviewTick(items, name, text, disabled) {
    var label = node("label"), tick = node("input");
    var checked = items.filter(reviewChecked).length;
    tick.type = "checkbox";
    tick.checked = checked === items.length;
    tick.indeterminate = (checked > 0 && checked < items.length) ||
      items.some(function (item) { return !item.action && item.boxes.length; });
    tick.disabled = disabled;
    tick.setAttribute("aria-label", name);
    tick.addEventListener("change", function () { decide(items, tick.checked); });
    label.append(tick, " " + text);
    return label;
  }

  function reviewPreview(item, text, disabled) {
    var button = reviewButton(text, function () { openReview(item.file, item.page, item); });
    button.disabled = disabled;
    return button;
  }

  var expandedReviews = new Set();
  var reviewFolder;
  var shownReview = null;
  function renderReview(v) {
    el("review-panel").hidden = !v.review;
    el("detect-rules").textContent = describeReviewRules(v);
    if (reviewFolder !== v.folder) {
      reviewFolder = v.folder;
      expandedReviews.clear();
    }
    if (v.review_error) { show("review-error", v.review_error); }
    var pending = v.originals.flatMap(function (o) {
      var document = (v.review || {})[o.name];
      return document ? document.items.filter(function (item) { return !item.action; }) : [];
    });
    el("make-review-notice").hidden = !pending.length;
    el("make-review-said").textContent = pending.length === 1 ? "1 review item is open in step 3."
      : pending.length + " review items are open in step 3.";
    el("redact").disabled = running(v) || savingReview;
    el("detect").disabled = running(v) || savingReview;

    var files = Object.keys(v.review || {});
    var select = el("review-file"), selected = select.value;
    select.disabled = running(v);
    var key = JSON.stringify([v.folder, v.review, selected, running(v), savingReview]);
    if (key === shownReview) { return; }
    if (select.options.length !== files.length + 1 ||
        files.some(function (name, i) { return select.options[i + 1].value !== name; })) {
      select.replaceChildren(new Option("All documents", ""));
      files.forEach(function (name) { select.add(new Option(name, name)); });
      if (files.includes(selected)) { select.value = selected; }
    }
    shownReview = JSON.stringify([v.folder, v.review, select.value, running(v), savingReview]);
    var available = files.filter(function (name) { return v.review[name].sha256; });
    el("review-open").disabled = running(v) || savingReview || (select.value ? !available.includes(select.value) : !available.length);
    var items = shownReviewItems(v), all = el("review-all");
    var editable = items.filter(function (item) { return v.review[item.file].sha256; });
    var checked = editable.filter(reviewChecked).length;
    var undecided = editable.some(function (item) { return !item.action && item.boxes.length; });
    all.checked = checked > 0 && checked === editable.length;
    all.indeterminate = undecided || (checked > 0 && checked < editable.length);
    all.disabled = !editable.length || running(v) || savingReview;
    var rows = el("review-rows");
    rows.replaceChildren();
    reviewGroups(items).forEach(function (group, key) {
      var item = group[0], multiple = group.length > 1;
      var row = node("tr"), field = node("td", item.kind);
      if (item.value) { field.appendChild(node("div", item.value)); }
      if (item.reason && !multiple) { field.appendChild(node("div", item.reason, "note")); }
      row.appendChild(field);
      var readable = !!v.review[item.file].sha256;
      var disabled = !readable || running(v) || savingReview;
      var place = node("td", readable && !multiple ? item.file + ", page " + (item.page + 1) : item.file);
      if (multiple) {
        var details = node("details");
        details.open = expandedReviews.has(key);
        details.addEventListener("toggle", function () {
          if (details.open) { expandedReviews.add(key); }
          else { expandedReviews.delete(key); }
        });
        details.appendChild(node("summary", group.length + " places"));
        group.forEach(function (occurrence, i) {
          var area = node("div");
          var page = "page " + (occurrence.page + 1);
          area.appendChild(reviewTick([occurrence], "Hide place " + (i + 1) + " on " + page, "Hide", disabled));
          if (readable) { area.appendChild(reviewPreview(occurrence, "Preview " + page, disabled)); }
          if (occurrence.reason) { area.appendChild(node("div", occurrence.reason, "note")); }
          details.appendChild(area);
        });
        place.appendChild(details);
      } else if (readable) {
        place.appendChild(reviewPreview(item, "Preview", disabled));
      }
      row.appendChild(place);
      var decision = node("td");
      var title = "Hide " + item.kind + " in " + item.file + (item.value ? ", " + item.value : "");
      decision.appendChild(reviewTick(group, title, multiple ? "Hide all places" : "Hide this area", disabled));
      if (!readable) {
        decision.appendChild(node("div", "Copy on hold", "note"));
      } else if (group.some(function (occurrence) { return !occurrence.action; })) {
        decision.appendChild(node("div", item.boxes.length ? "Open item. Tick to hide this area."
          : "Open item. Mark the area on the page or untick it.", "note"));
      }
      row.appendChild(decision);
      rows.appendChild(row);
    });
  }

  el("review-file").addEventListener("change", function () { renderReview(view); });
  el("make-review-open").addEventListener("click", function () { showDocumentReview(""); });
  el("review-all").addEventListener("change", function () {
    decide(shownReviewItems(view).filter(function (item) {
      return view.review[item.file].sha256;
    }), el("review-all").checked);
  });

  var preview = null, markStart = null, markEnd = null;
  var canvas = el("review-canvas"), dialog = el("review-dialog");
  function paintReview() {
    if (!preview || !preview.bitmap) { return; }
    var context = canvas.getContext("2d"), w = canvas.width, h = canvas.height;
    context.drawImage(preview.bitmap, 0, 0);
    context.lineWidth = Math.max(2, w / 350);
    function frame(box, color) {
      context.strokeStyle = color;
      context.strokeRect(box[0] * w, box[1] * h, (box[2] - box[0]) * w, (box[3] - box[1]) * h);
    }
    if (preview.places) {
      preview.places[preview.index].boxes.forEach(function (box) { frame(box, "#006be6"); });
      return;
    }
    var entry = view.review && view.review[preview.file];
    if (!entry) { return; }
    var items = entry.items;
    items.filter(function (item) {
      return item.page === preview.page && (item.action === "hide" || item.id === preview.id);
    }).forEach(function (item) {
      item.boxes.forEach(function (box) { frame(box, item.action === "hide" ? "#006be6" : "#b65d00"); });
    });
    if (markStart && markEnd) { frame(markBox(), "#bc1728"); }
  }

  function openSuggestion(places, index) {
    var place = places[index];
    openReview(place.file, place.page, null, places, index);
  }

  function openReview(file, page, item, places, index) {
    if (preview && preview.bitmap) { preview.bitmap.close(); }
    var current = {file: file, page: page, id: item ? item.id : null, bitmap: null, places: places, index: index};
    preview = current;
    markStart = markEnd = null;
    canvas.hidden = true;
    el("review-draw-save").disabled = true;
    el("review-confirm-empty").disabled = true;
    el("review-draw-save").textContent = item ? "Use marked area" : "Hide marked area";
    el("review-title").textContent = places ? "Preview suggestion" : "Review original";
    el("review-mark-note").hidden = el("review-actions").hidden = !!places;
    el("review-page-label").textContent = file + ", page " + (page + 1);
    el("review-prev").disabled = places ? index === 0 : page === 0;
    el("review-next").disabled = places ? index + 1 >= places.length : page + 1 >= view.review[file].pages;
    show("review-preview-error", "");
    if (!dialog.open) { dialog.showModal(); }
    var query = new URLSearchParams({file: file, page: String(page)});
    fetch((places ? "/api/suggest/preview?" : "/api/review/preview?") + query, {headers: {"X-Token": token}}).then(function (response) {
      if (!response.ok) { return response.json().then(function (error) { throw error; }); }
      return response.blob();
    }).then(function (blob) { return createImageBitmap(blob); }).then(function (bitmap) {
      if (preview !== current || !dialog.open) { bitmap.close(); return; }
      current.bitmap = bitmap;
      canvas.width = bitmap.width;
      canvas.height = bitmap.height;
      canvas.hidden = false;
      paintReview();
      updateEmptyConfirmation();
    }).catch(function (error) {
      if (preview === current) { show("review-preview-error", error.error || "That page could not be opened."); }
    });
  }

  function updateEmptyConfirmation() {
    var button = el("review-confirm-empty"), entry = preview && !preview.places && view.review[preview.file];
    if (!entry) { button.disabled = true; return; }
    button.textContent = entry.confirmed_empty ? "Undo no-redaction confirmation" : "Confirm no redaction needed";
    button.disabled = !preview.bitmap || entry.items.some(function (item) { return item.action !== "keep"; });
  }

  el("review-confirm-empty").addEventListener("click", function () {
    var file = preview.file;
    reviewAction("confirm-empty", {file: file, confirmed: !view.review[file].confirmed_empty},
                 "review-preview-error").then(function () {
      if (preview && preview.file === file) { updateEmptyConfirmation(); }
    });
  });

  function markBox() {
    return [Math.min(markStart[0], markEnd[0]), Math.min(markStart[1], markEnd[1]),
            Math.max(markStart[0], markEnd[0]), Math.max(markStart[1], markEnd[1])];
  }

  function point(event) {
    var bounds = canvas.getBoundingClientRect();
    return [Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
            Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height))];
  }

  canvas.addEventListener("pointerdown", function (event) {
    if (!preview || preview.places || !preview.bitmap || event.button !== 0) { return; }
    canvas.setPointerCapture(event.pointerId);
    markStart = markEnd = point(event);
    el("review-draw-save").disabled = true;
    paintReview();
  });
  canvas.addEventListener("pointermove", function (event) {
    if (canvas.hasPointerCapture(event.pointerId)) { markEnd = point(event); paintReview(); }
  });
  canvas.addEventListener("pointerup", function (event) {
    if (!canvas.hasPointerCapture(event.pointerId)) { return; }
    markEnd = point(event);
    var box = markBox();
    el("review-draw-save").disabled = box[2] - box[0] < 0.003 || box[3] - box[1] < 0.003;
    paintReview();
  });
  el("review-draw-save").addEventListener("click", function () {
    var picked = preview;
    reviewAction("mark", {file: picked.file, page: picked.page, id: picked.id, box: markBox()},
                 "review-preview-error").then(function (v) {
      if (!v || preview !== picked || !dialog.open) { return; }
      markStart = markEnd = null;
      el("review-draw-save").disabled = true;
      paintReview();
      updateEmptyConfirmation();
    });
  });
  el("review-open").addEventListener("click", function () {
    var file = el("review-file").value || Object.keys(view.review).find(function (name) {
      return view.review[name].sha256;
    });
    if (file) { openReview(file, 0); }
  });
  function turnReviewPage(offset) {
    if (preview.places) { openSuggestion(preview.places, preview.index + offset); }
    else { openReview(preview.file, preview.page + offset); }
  }
  el("review-prev").addEventListener("click", function () { turnReviewPage(-1); });
  el("review-next").addEventListener("click", function () { turnReviewPage(1); });
  el("review-close").addEventListener("click", function () { dialog.close(); });
  dialog.addEventListener("close", function () {
    if (preview && preview.bitmap) { preview.bitmap.close(); }
    preview = null;
    canvas.width = canvas.height = 1;
  });

  // --- 4. the copies ---------------------------------------------------------------------
  el("redact").addEventListener("click", function () { startJob("/api/redact", {}); });
  // the originals ticked in the table, written again; the others' copies are left as they are
  var again = [];
  el("redact-ticked").addEventListener("click", function () {
    var chosen = again.slice();
    again = [];
    startJob("/api/redact", {only: chosen});
  });
  el("blackout-pictures").addEventListener("change", function () {
    saveRules({blackout_unreadable_pictures: el("blackout-pictures").checked}).catch(function () {});
  });
  function showAgain() {
    el("redact-ticked").disabled = !again.length || running(view) || savingReview;
    el("redact-ticked").textContent = again.length === 1 ? "Redact the 1 ticked file again"
      : again.length ? "Redact the " + again.length + " ticked files again" : "Redact the ticked files again";
  }

  // [[{text, page}]] as one entry per text with its pages: "“Casey Example” on page(s) 3, 7; …"
  function byText(lists) {
    var pages = {}, order = [];
    lists.forEach(function (list) {
      list.forEach(function (x) {
        if (!pages[x.text]) { pages[x.text] = []; order.push(x.text); }
        if (pages[x.text].indexOf(x.page) < 0) { pages[x.text].push(x.page); }
      });
    });
    return order.map(function (t) { return "“" + t + "” on page(s) " + pages[t].join(", "); }).join("; ");
  }

  // pictures by their place: "page 551, bottom centre (1.2 in from the left, 9 in from the top,
  // 6 by 0.5 in)"
  function places(list) {
    return list.map(function (x) {
      return "page " + x.page + ", " + x.part + " (" + x.from_left_in + " in from the left, " +
        x.from_top_in + " in from the top, " + x.width_in + " by " + x.height_in + " in)";
    }).join("; ");
  }

  function renderReport(files) {
    var rows = el("report-rows");
    rows.textContent = "";
    el("report").hidden = !files.length;
    el("redact-ticked").hidden = !files.length;
    // a tick kept for an original the table still lists
    again = again.filter(function (n) { return files.some(function (f) { return f.original === n; }); });
    files.forEach(function (f) {
      var row = node("tr");
      var cell = node("td"), tick = document.createElement("input");
      tick.type = "checkbox";
      tick.className = "again";
      tick.checked = again.indexOf(f.original) >= 0;
      tick.setAttribute("aria-label", "Redact " + f.original + " again");
      tick.addEventListener("change", function () {
        again = tick.checked ? again.concat([f.original]) : without(again, f.original);
        showAgain();
      });
      cell.appendChild(tick);
      row.appendChild(cell);
      row.appendChild(node("td", f.original));
      if (f.status === "written") {
        row.appendChild(node("td", f.output, "written"));
        var said = f.redactions + (f.redactions === 1 ? " place" : " places") + " blacked out";
        if (f.kind === "scan") { said += "; a scan, painted out of its picture where ytax-paperwork reads it"; }
        if (f.flattened) { said += "; a fillable form, its fields made part of the page first"; }
        if (f.untagged) { said += "; its accessibility tags taken off"; }
        // what is blacked out is not listed again (seen 2026-11-05); only what to look at is
        if (f.figures_taken && f.figures_taken.length) {
          said += "; an amount printed on the same line as an identifier was blacked out with it, " +
            "on page(s) " + f.figures_taken.map(function (m) { return m.page; }).join(", ");
        }
        if (f.picture_pages && f.picture_pages.length) {
          said += "; pictures with words in them were kept, any rule's match read in them " +
            "blacked out: look at them on page(s) " + f.picture_pages.join(", ");
        }
        if (f.pictures_left && f.pictures_left.length) {
          var showing = f.pictures_left.filter(function (x) { return !x.blank; });
          if (showing.length) {
            said += ". Pictures with no words of their own that could not be taken out, still " +
              "printed: " + places(showing) + ". Look at them before you share it" +
              (f.pictures_blacked_out ? "" : ", or tick Take out pictures OCR reads no words in, " +
               "and black out where they were, tick this row and write it again");
            row.className = "warn";
          }
        }
        if (f.in_structure && f.in_structure.length) {
          said += ". Still in the file's structure, though no page shows it (a tag, a field's " +
            "value, a form object): " + f.in_structure.map(function (x) {
              return "“" + x.text + "”" + (x.pages.length ? " on page(s) " + x.pages.join(", ") : "") +
                (x.elsewhere ? (x.pages.length ? " and" : "") + " elsewhere in the file, on no page" : "");
            }).join("; ") + ". It can be copied out of the file: take those pages out of the copy, " +
            "or hide it there, before you share it";
          row.className = "warn";
        }
        if (f.still_matching && f.still_matching.length) {
          said += ". Not hidden, though a rule matches it: " + byText(f.still_matching.map(function (m) {
            return m.left.map(function (x) { return {text: x.text + " (" + x.rule + ")", page: m.page}; });
          })) + ". Hide what is left there before you share it";
          row.className = "warn";
        }
        row.appendChild(node("td", said));
      } else if (f.status === "copied") {
        row.appendChild(node("td", f.output, "refused"));
        var copied = f.redactions === 0 ? f.reason
          : "Copied over unchanged: " + f.reason + ". Nothing in it is hidden: read it before you share it.";
        row.appendChild(node("td", copied));
        row.className = "warn";
      } else {
        row.appendChild(node("td", "Not copied", "refused"));
        var reason = node("td", f.reason);
        if (f.review_pending && view.review && view.review[f.original]) {
          var open = reviewButton("Review this file", function () {
            goTab(3);
            if (shownTab === 3) {
              showSub("b");
              showDocumentReview(f.original);
              el("review-file").focus();
            }
          });
          var link = node("div");
          link.appendChild(open);
          reason.appendChild(link);
        }
        row.appendChild(reason);
      }
      rows.appendChild(row);
    });
  }

  // --- 5. Markdown -----------------------------------------------------------------------
  // the copies are ticked once there are any, else the originals; a tick the person changes stays
  var mdTouched = false;
  each("input[name=md-source]", function (b) { b.addEventListener("change", function () { mdTouched = true; }); });

  el("markdown").addEventListener("click", function () {
    var sources = [];
    each("input[name=md-source]", function (b) { if (b.checked) { sources.push(b.value); } });
    if (!sources.length) { show("markdown-error", "Tick the copies, the originals, or both."); return; }
    startJob("/api/markdown", {sources: sources});
  });

  // the prompt for an AI assistant: copied whole, or selected for the person to copy
  el("ai-prompt-copy").addEventListener("click", function () {
    function selected() {
      el("ai-prompt").focus();
      el("ai-prompt").select();
      el("ai-prompt-note").textContent = "The prompt is selected: press Ctrl+C to copy it.";
    }
    if (!navigator.clipboard) { selected(); return; }
    navigator.clipboard.writeText(el("ai-prompt").value).then(function () {
      el("ai-prompt-note").textContent = "Copied.";
    }, selected);
  });

  function renderMarkdown(v) {
    if (!mdTouched) {
      el("md-redacted").checked = v.copies > 0 || !!v.review;
      el("md-originals").checked = !v.copies && !v.review;
    }
    var box = el("markdown-files");
    box.textContent = "";
    if (!v.markdown) { return; }
    v.markdown.runs.forEach(function (md) {
      var part = node("div", null, "md-run");
      part.appendChild(node("h3", md.source === "redacted" ? "From the redacted copies, into " + md.out
                                                           : "From the originals, into " + md.out));
      var list = node("ul", null, "files");
      md.files.forEach(function (f) {
        list.appendChild(f.md ? node("li", f.file + " → " + md.out + "/" + f.md)
                              : node("li", f.file + ": no Markdown, " + f.error, "refused"));
      });
      md.no_copy.forEach(function (name) {
        list.appendChild(node("li", name + ": no redacted copy, so no Markdown (its original is not read here)",
                              "refused"));
      });
      if (!md.files.length && !md.no_copy.length) {
        list.appendChild(node("li", md.source === "redacted" ? "No redacted files yet: redact them in step 4."
                                                             : "No originals yet.", "held"));
      }
      part.appendChild(list);
      box.appendChild(part);
    });
  }

  // --- the whole page --------------------------------------------------------------------
  function render(v) {
    view = v;
    markTabs(v);
    if (!v.folder) {
      if (v.suggested && !el("folder").value) { el("folder").value = v.suggested; }
      showTab(1);
      return v;
    }
    el("folder").value = v.windows || v.folder;
    var now = el("folder-now");
    now.textContent = "Working in " + (v.windows || v.folder) + ".";
    now.hidden = false;
    var sep = (v.windows || v.folder).indexOf("\\") >= 0 ? "\\" : "/";
    el("originals-path").textContent = (v.windows || v.folder) + sep + "originals";
    var list = el("originals");
    list.textContent = "";
    v.originals.forEach(function (o) {
      list.appendChild(node("li", o.name + (o.scan ? " (a picture: read as a scan)" : "")));
    });
    if (!v.originals.length) { list.appendChild(node("li", "No documents there yet.", "held")); }
    // a rules file that is there and cannot be read: said where the folder is chosen and where
    // the rules are, never taken as no rules
    show("folder-rules-unreadable", v.rules.unreadable);
    show("rules-unreadable", v.rules.unreadable);
    renderRules(v);
    renderSuggestions(v);
    renderReport(v.report);
    renderMarkdown(v);
    el("blackout-pictures").checked = !!v.rules.blackout_unreadable_pictures;
    showJob(v);
    renderReview(v);
    if (v.suggest_hint) { el("suggest-note").textContent = v.suggest_hint; }
    updateNamePicker(v);
    showAgain();          // after showJob, which enables every button once a job ends
    return v;
  }

  // --- the steps taken, kept to follow a problem back (steps.py): which button, tab or tick by
  // the page's own names, a row by its place, how many characters were typed; never a value ---
  var stepsWaiting = [], stepsTimer = null;

  function where(n) {
    if (n.id) { return {at: "#" + n.id}; }
    var attrs = ["data-go", "data-sub", "data-sub-go", "data-group"];
    for (var a = 0; a < attrs.length; a++) {
      if (n.hasAttribute(attrs[a]) && attrs[a] !== "data-group") {
        return {at: n.tagName.toLowerCase() + "[" + attrs[a] + "='" + n.getAttribute(attrs[a]) + "']"};
      }
    }
    var home = n.parentNode && n.parentNode.closest ? n.parentNode.closest("[id]") : null;
    var tag = n.tagName.toLowerCase() + (n.type === "checkbox" ? "[type=checkbox]" : "") +
      (n.classList.contains("pick-group") ? ".pick-group" : n.classList.contains("pick-one") ? ".pick-one" : "");
    if (!home) { return {at: tag}; }
    return {at: "#" + home.id + " " + tag, n: Array.prototype.indexOf.call(home.querySelectorAll(tag), n)};
  }

  function step(e) {
    stepsWaiting.push(e);
    if (!stepsTimer) { stepsTimer = setTimeout(sendSteps, 1500); }
  }

  function sendSteps() {
    stepsTimer = null;
    if (!stepsWaiting.length) { return Promise.resolve(); }
    var events = stepsWaiting;
    stepsWaiting = [];
    return call("POST", "/api/steps", {events: events}).catch(function () {});
  }

  document.addEventListener("click", function (e) {
    var n = e.target.closest && e.target.closest("button, summary, input[type=checkbox]");
    if (!n) { return; }
    var said = where(n);
    said.do = n.type === "checkbox" ? (n.checked ? "tick" : "untick") : "click";
    step(said);
  }, true);
  document.addEventListener("change", function (e) {
    var n = e.target;
    if (!n || n.tagName !== "INPUT" || n.type !== "text") { return; }
    var said = where(n);
    said.do = "type";
    said.chars = String(n.value || "").length;
    step(said);
  }, true);
  window.addEventListener("error", function (e) {
    step({do: "page error", msg: String(e.message || "") + " (line " + (e.lineno || 0) + ")"});
  });
  window.addEventListener("pagehide", sendSteps);
  step({do: "page opened"});
  el("steps-save").addEventListener("click", function () {
    el("steps-note").textContent = "";
    sendSteps().then(function () { return call("POST", "/api/steps/report", {}); }).then(function (d) {
      el("steps-note").textContent = "Saved as " + d.path + ". It holds no names, numbers or file names.";
    }).catch(function (e) { el("steps-note").textContent = (e && e.error) || "The steps could not be saved."; });
  });

  // The same notes apply to a button wherever it appears, including results built later.
  var actionNotes = {
    browse: "Opens a folder picker. After you choose a folder, the page opens it as your working folder.",
    "use-folder": "Opens this working folder and reads its files and saved choices. The page then shows the next step.",
    "look-again": "Refreshes the originals list for this folder.",
    "rules-help": "Opens help on strings, labels, and patterns.",
    "add-literal": "Saves this exact text as a string to hide when you redact.",
    "add-pattern": "Saves this regular expression as a pattern to hide when you redact.",
    "add-label": "Saves this caption as a label. Text found for the caption can be hidden when you redact.",
    "name-suggest": "Lists other ways the name can be written. Your rules change when you add the names you choose.",
    "name-add": "Saves the selected spellings as strings to hide.",
    detect: "Finds private information using your rules and saves the review choices. The results open on this step.",
    suggest: el("help-suggest-definition").textContent.trim().replace(/\s+/g, " "),
    "add-ticked": "Saves the ticked suggestions as strings to hide when you redact.",
    "review-all": "Sets the hide choice for every finding in the list you are viewing. Your choices are saved.",
    "tick-all": "Changes which suggestions are ticked in this list.",
    "review-open": "Opens the selected original so you can mark an area for review.",
    "review-prev": "Goes to the previous page in this preview.",
    "review-next": "Goes to the next page in this preview.",
    "review-draw-save": "Saves the marked area as a choice to hide. The area is covered when you make the copy.",
    "review-confirm-empty": "Saves or removes your confirmation that this file needs no redaction.",
    "review-close": "Closes this preview and returns to the list.",
    "help-close": "Closes the help and returns to your rules.",
    "make-review-open": "Opens the review list so you can resolve open items.",
    redact: "Makes redacted copies using your rules and review choices. The results show which copies were written.",
    "redact-ticked": "Makes fresh copies for the files ticked in the results.",
    markdown: "Writes Markdown for the selected files and lists what it made.",
    "ai-prompt-copy": "Copies the prompt so you can paste it.",
    "steps-save": "Saves a report of the steps taken in this working folder.",
    quit: "Closes the page and stops ytax-paperwork.",
    "quit-bottom": "Closes the page and stops ytax-paperwork.",
    "job-guard-stop": "Stops the current job and opens the step you chose.",
    "job-guard-stay": "Leaves the current job running and stays on this step.",
    stop: "Stops the current job at the next point where it can stop. Finished files stay available.",
    preview: "Opens the page and outlines the matching place. In a suggestion preview, Next and Previous show its other locations.",
    remove: "Removes this rule from your saved rules.",
    rule: "Saves this label or pattern as a rule to use when making copies.",
    navigate: "Opens the indicated step without changing your saved choices."
  };
  var helpNote = node("div", null, "action-note"), activeInfo = null;
  helpNote.id = "action-help-note";
  helpNote.hidden = true;
  helpNote.setAttribute("role", "tooltip");
  document.body.appendChild(helpNote);

  function closeActionNote() {
    if (activeInfo) {
      activeInfo.setAttribute("aria-expanded", "false");
      activeInfo.removeAttribute("aria-describedby");
    }
    activeInfo = null;
    helpNote.hidden = true;
  }

  function actionNoteKey(action) {
    if (actionNotes[action.id]) { return action.id; }
    if (action.classList.contains("job-stop")) { return "stop"; }
    if (action.closest("#review-rows, #suggestion-rows") && action.textContent.startsWith("Preview")) { return "preview"; }
    if (action.textContent === "Review this file") { return "make-review-open"; }
    if (action.textContent === "Remove") { return "remove"; }
    if (action.closest(".group-head")) { return "rule"; }
    return "navigate";
  }

  function showActionNote(action, info) {
    var alreadyOpen = activeInfo === info;
    closeActionNote();
    if (alreadyOpen) { return; }
    (info.closest("dialog") || document.body).appendChild(helpNote);
    helpNote.textContent = actionNotes[actionNoteKey(action)];
    helpNote.hidden = false;
    var anchor = info.getBoundingClientRect();
    helpNote.style.left = Math.max(8, Math.min(anchor.left, window.innerWidth - helpNote.offsetWidth - 8)) + "px";
    var below = anchor.bottom + 6;
    helpNote.style.top = (below + helpNote.offsetHeight < window.innerHeight ? below
      : Math.max(8, anchor.top - helpNote.offsetHeight - 6)) + "px";
    activeInfo = info;
    info.setAttribute("aria-expanded", "true");
    info.setAttribute("aria-describedby", helpNote.id);
  }

  function attachActionInfo() {
    if (activeInfo && (!activeInfo.isConnected || !activeInfo.getClientRects().length)) { closeActionNote(); }
    each("button:not(.action-info), #review-all, #tick-all", function (action) {
      var anchor = action.type === "checkbox" ? action.closest("label") || action : action;
      var wrap = anchor.parentNode, info = anchor.nextElementSibling;
      if (!wrap.classList.contains("explained-action") || !info || !info.classList.contains("action-info")) {
        var wrapper = node("span", null, "explained-action");
        wrap.insertBefore(wrapper, anchor);
        wrapper.appendChild(anchor);
        info = node("button", "i", "action-info");
        info.type = "button";
        info.setAttribute("aria-expanded", "false");
        info.setAttribute("aria-controls", helpNote.id);
        wrapper.appendChild(info);
        info.addEventListener("click", function () { showActionNote(action, info); });
      }
      var name = action.id === "review-all" ? "Hide all shown" :
        action.getAttribute("aria-label") || action.textContent.trim() || "Stop";
      var label = "About " + name.replace(/^\d+\s*/, "");
      if (info.getAttribute("aria-label") !== label) { info.setAttribute("aria-label", label); }
    });
  }

  document.addEventListener("click", function (e) {
    if (activeInfo && !e.target.closest(".action-info") && !helpNote.contains(e.target)) { closeActionNote(); }
  });
  document.addEventListener("keydown", function (e) {
    if (activeInfo && e.key === "Escape") {
      e.preventDefault();
      closeActionNote();
    }
  }, true);
  window.addEventListener("resize", closeActionNote);
  window.addEventListener("scroll", closeActionNote, true);
  new MutationObserver(attachActionInfo).observe(document.body, {childList: true, subtree: true});
  attachActionInfo();

  showSub(shownSub);
  el("look-again").addEventListener("click", function () { call("GET", "/api/state").then(render); });
  call("GET", "/api/state").then(function (v) {
    render(v);
    if (v.folder) { showTab(waitingOn(v)); }
    if (running(v)) { showTab(JOB_TAB[v.job.what]); watch(); }
  });
  // a ytax-paperwork with no window of its own ends once no page has asked anything for 5 minutes
  var alive = setInterval(function () { call("GET", "/api/state").catch(function () {}); }, 30000);
  function quit() {
    if (running(view) && !window.confirm("ytax-paperwork is still working. Stop it and close?")) { return; }
    sendSteps().then(function () { return call("POST", "/api/quit", {}); }).then(function () {
      clearInterval(alive);
      if (polling) { clearInterval(polling); polling = null; }
      each("main > :not(#closed), header > :not(h1)", function (n) { n.hidden = true; });
      el("closed").hidden = false;
    });
  }
  el("quit").addEventListener("click", quit);
  el("quit-bottom").addEventListener("click", quit);
}());
