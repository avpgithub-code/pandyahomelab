/* Ask the Analyst (PHL-55, F5 §5). A question goes to /cricket/ask/api/v1/ask/stream; progress arrives as
   Server-Sent Events, then the checked reply whole. No cookies and no browser storage: the conversation's id
   lives only in this page. */
(function () {
  "use strict";
  const { h, date } = window.cricstat;
  const ASK = "/cricket/ask/api/v1";
  const ESTIMATE = "A statistical estimate from past results, not a tip and not betting advice.";
  const $ = (id) => document.getElementById(id);
  const form = $("ask-form"), box = $("ask-q"), log = $("ask-log"), send = $("ask-send"), fresh = $("ask-new");
  let conversation = null, busy = false, asOf = null;

  const count = () => { $("ask-count").textContent = box.value.length; };
  const say = (text) => { $("ask-status").textContent = text; };
  const show = (el) => el.scrollIntoView({ block: "nearest" });
  const head = $("ask-head"), players = head.querySelector(".ask-run");
  // Whether any useful part of the title's pitch is on screen, below the menu.
  const titleSeen = () => {
    const r = head.getBoundingClientRect(), menu = document.querySelector(".site-nav").getBoundingClientRect();
    return r.bottom - 24 > Math.max(0, menu.bottom) && r.top < window.innerHeight;
  };

  const LOW = 3;   // this few left and the whole line is highlighted

  function quota(left, closed) {
    const el = $("ask-quota"), known = left !== null && left !== undefined;
    el.classList.toggle("ask-low", known && left <= LOW);
    if (!known) { el.textContent = "Resets at midnight UTC"; return; }
    if (closed) { el.textContent = "Today's limit for all visitors is reached; come back after midnight UTC"; return; }
    if (!left) { el.textContent = "No questions left today; come back after midnight UTC"; return; }
    el.replaceChildren(h("strong", { class: "ask-left" }, String(left)),
      (left === 1 ? " question" : " questions") + " left today (resets at midnight UTC)");
  }

  /* What to tell the visitor about a request that got no reply. The agent says why in {detail}; Nginx's and
     Cloudflare's own error pages are HTML, so they are never shown. */
  function why(status, detail) {
    if (typeof detail === "string" && detail) return detail;
    if (status === 429) return "Too many questions in a short time. Please wait a minute and ask again.";
    if (status === 422) return "That question couldn't be read. Please keep it under 500 characters.";
    return "Ask the Analyst isn't available at the moment. Please try again later.";
  }
  function failed(message) { const e = new Error(message); e.shown = true; return e; }

  /* The stream's events, one at a time. A line starting with ":" only says it is still working. */
  async function events(res, each) {
    const reader = res.body.getReader(), decoder = new TextDecoder();
    let held = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      held += decoder.decode(value, { stream: true });
      const blocks = held.split("\n\n");
      held = blocks.pop();
      for (const block of blocks) {
        let name = "", data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) name = line.slice(7);
          else if (line.startsWith("data: ")) data += line.slice(6);
        }
        if (name && each(name, JSON.parse(data)) === false) { reader.cancel(); return; }
      }
    }
  }

  async function reply(question, step) {
    const res = await fetch(ASK + "/ask/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(conversation ? { question, conversation_id: conversation } : { question }),
    });
    if (!res.ok) {
      let body = null;
      try { body = await res.json(); } catch (e) { /* an error page */ }
      throw failed(why(res.status, body && body.detail));
    }
    let answer = null, error = null;
    await events(res, (name, data) => {
      if (name === "progress") step(data.text);
      else if (name === "answer") answer = data;
      else if (name === "error") error = why(data.status, data.detail);
      return !(answer || error);
    });
    if (error) throw failed(error);
    if (!answer) throw new Error("ended early");
    return answer;
  }

  function card(a) {
    return h("div", { class: "card ask-a" }, [
      a.interpreted_as && h("p", { class: "tiny muted" }, "Interpreted as: " + a.interpreted_as),
      h("p", { class: "ask-text" }, a.text),
      a.forecast && h("p", { class: "ask-estimate small" }, ESTIMATE),
      a.outcome === "answer" && asOf && h("p", { class: "tiny muted" }, "Data up to " + date(asOf)),
    ]);
  }

  async function ask(question) {
    busy = true;
    send.disabled = fresh.disabled = true;
    const steps = h("ul", { class: "ask-steps" });
    const run = players.cloneNode(true);       // shown only while the title is out of sight
    run.classList.add("ask-reply-run", "bowling");
    run.hidden = true;
    players.classList.add("bowling");
    const waiting = h("div", { class: "card ask-a" }, [run, steps]);
    const turn = h("li", {}, [h("p", { class: "ask-q" }, question), waiting]);
    log.appendChild(turn);
    const step = (text) => {
      steps.appendChild(h("li", {}, text)); say(text); show(waiting);
      run.hidden = titleSeen();
      if (!run.hidden) show(waiting);
    };
    step("Sending your question");
    box.value = ""; count();
    let out;
    try {
      const a = await reply(question, step);
      conversation = a.conversation_id;
      if (a.remaining_today !== null) quota(a.remaining_today);
      out = card(a);
      say(a.text);
    } catch (e) {
      const message = e.shown ? e.message
        : "The connection dropped before the reply arrived. Please check your network and ask again.";
      out = h("div", { class: "card ask-a ask-error" }, h("p", {}, message));
      say(message);
      if (!box.value) { box.value = question; count(); }   // so it needn't be typed again
      loadQuota();
    }
    players.classList.remove("bowling");
    waiting.replaceWith(out);
    show(out);
    busy = false;
    send.disabled = fresh.disabled = false;
    fresh.hidden = !conversation;
  }

  async function getJson(url) {
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error("HTTP " + res.status);
    return res.json();
  }
  function loadQuota() {
    getJson(ASK + "/quota").then((q) => quota(q.remaining_today, q.closed_today), () => quota(null));
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const question = box.value.trim();
    if (question && !busy) ask(question);
  });
  box.addEventListener("input", count);
  box.addEventListener("keydown", (e) => {         // Enter asks; Shift+Enter starts a new line
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  });
  fresh.addEventListener("click", () => {
    conversation = null;
    log.replaceChildren();
    fresh.hidden = true;
    say("New conversation");
    box.focus();
  });
  // An example fills the box; the visitor decides whether to spend a question on it.
  document.querySelectorAll(".ask-try .btn").forEach((b) => b.addEventListener("click", () => {
    box.value = b.textContent; count(); box.focus();
  }));

  // A link from another page may carry a question after "#q=" (PHL-58): fill the box, never send it.
  (function fromLink() {
    if (!location.hash.startsWith("#q=")) return;
    try { box.value = decodeURIComponent(location.hash.slice(3)).slice(0, box.maxLength); } catch (e) { return; }
    history.replaceState(null, "", location.pathname);   // a reload keeps what the visitor has typed since
    count(); box.focus();
  })();

  /* The boxes beside the question (PHL-70). One fact per box per visit, chosen at random; nothing rotates.
     "Ask about this" fills the question box and does not send. */
  const pick = (list) => list[Math.floor(Math.random() * list.length)];
  const whole = (n) => n.toLocaleString("en-GB");
  function fillBox(id, f) {
    const el = $(id), part = (cls) => el.querySelector(cls), button = part(".btn");
    window.cricstat.scoreText(part(".ask-num"), f.num);
    part(".ask-unit").textContent = f.unit;
    part(".ask-fact").textContent = f.text;
    part(".ask-note").textContent = f.note || "";
    button.hidden = !f.question;
    button.onclick = f.question ? () => { box.value = f.question; count(); box.focus(); } : null;
    el.hidden = false;
  }

  /* World Cup records, men's ODI World Cups 2003 to 2023. Saved here: they don't move before 2 October 2027.
     Once 2027 matches are in the data, refresh them. */
  const RECORDS = [
    ["1,673", "runs", "Virat Kohli has the most runs, ahead of Kumar Sangakkara's 1,525.",
      "Who has scored the most runs in men's ODI World Cups since 2003?"],
    ["13", "stumpings", "Kumar Sangakkara has the most stumpings. MS Dhoni is next with 7.",
      "Who has the most stumpings in men's ODI World Cups since 2003?"],
    ["61", "wickets", "Mitchell Starc has the most wickets, ahead of Muttiah Muralitharan's 52.",
      "Who has taken the most wickets in men's ODI World Cups since 2003?"],
    ["237", "highest score", "Martin Guptill's 237 is the highest score, ahead of Chris Gayle's 215.",
      "What is the highest individual score in men's ODI World Cups since 2003?"],
    ["49", "sixes", "Rohit Sharma has hit the most sixes, two more than Chris Gayle.",
      "Who has hit the most sixes in men's ODI World Cups since 2003?"],
  ];
  const record = pick(RECORDS);
  fillBox("box-wc", { num: record[0], unit: record[1], text: record[2], question: record[3],
    note: "Men's ODI World Cups, 2003 to 2023. Matches against Afghanistan are not counted." });

  /* Days to the first match, from the visitor's clock; gone after the final. */
  function road() {
    const now = Date.now(), start = Date.UTC(2027, 9, 2), over = Date.UTC(2027, 10, 22);
    if (now >= over) return;
    const on = now >= start, question = "Which team has the best chance of winning the 2027 World Cup?";
    const starts = on ? "" : "Starts 2 October 2027.";   // the seal names the hosts
    const show = (forecast, note) => fillBox("box-road", {
      num: on ? "LIVE" : String(Math.ceil((start - now) / 864e5)),
      unit: on ? "The World Cup is on" : "days to go",
      text: (starts + forecast).trim(), question, note });
    show("", "");
    getJson("/cricket/api/v1/forecasts/wc-2027/latest").then(({ data }) => {
      const top = data.teams.slice().sort((a, b) => b.probabilities.champion - a.probabilities.champion).slice(0, 3);
      show(" cricstat's forecast: " + top.map((t) => t.team + " " + (100 * t.probabilities.champion).toFixed(1) + "%").join(", ") + ".",
        "A statistical estimate, not a tip or betting advice. Results to " + date(data.forecast.data_as_of) + ".");
    }).catch(() => { /* the countdown stands on its own */ });
  }
  road();

  /* Did you know: read from the stats API, so the figures follow the data. Hidden if the request fails. */
  const name = (r) => r.full_name || r.name;
  // A leaderboard's top two as a fact; a tie for first says "joint".
  function leader(query, value, f) {
    return async () => {
      const { data, meta } = await getJson("/cricket/api/v1/leaderboards/" + query + "&limit=2");
      const [a, b] = data, num = value(a), tie = value(b) === num;
      return { num, unit: f.unit, question: f.question,
        text: tie ? name(a) + " and " + name(b) + " are joint " + f.joint + "." : f.text(name(a), name(b), value(b)),
        note: (f.note ? f.note(meta) + " " : "") + "Data up to " + date(meta.data_as_of) + "." };
    };
  }
  const FACTS = [
    leader("batting?metric=sixes&scope=T20I&gender=male", (r) => whole(r.sixes), {
      unit: "sixes", joint: "first for sixes in men's T20Is", question: "Who has hit the most sixes in men's T20Is?",
      text: (a, b, n) => a + " has hit the most sixes in men's T20Is, ahead of " + b + "'s " + n + "." }),
    leader("bowling?metric=economy&scope=T20I&gender=male&phase=death", (r) => window.cricstat.ratio(r.economy), {
      unit: "economy at the death", joint: "best for death-overs economy in men's T20Is",
      question: "Best death-overs economy in men's T20Is",
      text: (a) => a + " has the best death-overs economy in men's T20Is.",
      note: (m) => "At least " + whole(m.qualification.min_balls) + " balls." }),
    leader("batting?metric=hundreds&scope=ODI&gender=female&from=2015-01-01", (r) => whole(r.hundreds), {
      unit: "ODI hundreds", joint: "first for women's ODI hundreds since 2015",
      question: "Most ODI hundreds by women since 2015",
      text: (a, b, n) => a + " has the most women's ODI hundreds since 2015, ahead of " + b + " with " + n + "." }),
    leader("bowling?metric=wickets&scope=TEST&gender=male", (r) => whole(r.wickets), {
      unit: "Test wickets", joint: "first for men's Test wickets since December 2001",
      question: "Who has taken the most wickets in men's Tests?",
      text: (a, b, n) => a + " has the most men's Test wickets since December 2001, ahead of " + b + " with " + n + "." }),
    leader("bowling?metric=wickets&scope=T20I&gender=female", (r) => whole(r.wickets), {
      unit: "T20I wickets", joint: "first for women's T20I wickets",
      question: "Who has taken the most wickets in women's T20Is?",
      text: (a, b, n) => a + " has the most women's T20I wickets, ahead of " + b + " with " + n + "." }),
    leader("batting?metric=strike_rate&scope=T20I&gender=male", (r) => window.cricstat.ratio(r.strike_rate), {
      unit: "strike rate", joint: "best for strike rate in men's T20Is",
      question: "Best batting strike rate in men's T20Is",
      text: (a) => a + " has the best batting strike rate in men's T20Is.",
      note: (m) => "At least " + whole(m.qualification.min_balls) + " balls faced." }),
    async () => {
      const { data, meta } = await getJson("/cricket/api/v1/status");
      return { num: window.cricstat.compact(data.build.deliveries), unit: "balls bowled",
        text: "cricstat holds every ball of " + whole(data.counts.matches) + " matches, men's and women's.",
        question: "How many matches does cricstat cover?", note: "Data up to " + date(meta.data_as_of) + "." };
    },
  ];
  pick(FACTS)().then((f) => fillBox("box-dyk", f)).catch(() => { /* the box stays hidden */ });

  getJson("/cricket/api/v1/health").then((s) => {
    asOf = s.data_as_of;
    if (asOf) $("ask-asof").textContent = "The data goes up to " + date(asOf) + ".";
  }, () => { /* the date is left out */ });
  loadQuota();
  count();
})();
