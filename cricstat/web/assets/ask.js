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

  function quota(left) {
    const el = $("ask-quota"), known = left !== null && left !== undefined;
    el.classList.toggle("ask-low", known && left <= LOW);
    if (!known) { el.textContent = "Resets at midnight UTC"; return; }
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
    getJson(ASK + "/quota").then((q) => quota(q.remaining_today), () => quota(null));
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

  getJson("/cricket/api/v1/health").then((s) => {
    asOf = s.data_as_of;
    if (asOf) $("ask-asof").textContent = "The data goes up to " + date(asOf) + ".";
  }, () => { /* the date is left out */ });
  loadQuota();
  count();
})();
