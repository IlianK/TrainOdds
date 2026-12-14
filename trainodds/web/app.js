"use strict";

const $ = (id) => document.getElementById(id);
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const LONG_DAYS = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const RESULTS = ["ok", "late", "very"];
const STORE = "trainodds";
const FIRST = {
  from: ["Frankfurt (Main) Hbf"], to: ["Köln Hbf", "Köln Messe/Deutz"], mode: "arrive", by: "09:45",
  tolerance: 5, changes: "yes", change: 5, goal: "0.9", trains: "all", days: "01234",
};
let answer = null, chosen = 0, latest = 0;
let everyTrain = null; // all trains of the day, fetched once they are needed
let expanded = { earlier: 0, later: 0, day: false };
const MORE = 5; // trains that "Earlier" and "Later" add

// Text always goes in as text, never as HTML
function make(tag, options = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(options)) {
    if (name === "text") element.textContent = value;
    else if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (value !== undefined && value !== false) element.setAttribute(name, value);
  }
  element.append(...children.filter((c) => c !== null));
  return element;
}

function draw(tag, options = {}, ...children) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(options)) {
    if (name === "text") element.textContent = value;
    else element.setAttribute(name, value);
  }
  element.append(...children);
  return element;
}

// Never claims 100% unless every single day went well
function percent(share, sure = false) {
  const rounded = Math.round(share * 100);
  return `${rounded === 100 && !sure ? 99 : rounded === 0 && share > 0 ? 1 : rounded}%`;
}
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const duration = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`);
const total = (row) => row.ok + row.late + row.very;
const dateText = (date) => { const d = new Date(`${date}T12:00`); return `${DAYS[(d.getDay() + 6) % 7]}, ${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`; };
const monthText = (key) => `${MONTHS[+key.slice(5) - 1]} ${key.slice(0, 4)}`;

// ---- Tooltip, for mouse and keyboard ----

function tip(element, title, text) {
  const show = (x, y) => {
    $("tip").replaceChildren(make("strong", { text: title }), text);
    $("tip").hidden = false;
    const box = $("tip").getBoundingClientRect();
    $("tip").style.left = `${Math.max(8, Math.min(x + 14, innerWidth - box.width - 8))}px`;
    $("tip").style.top = `${y + 18 + box.height > innerHeight ? y - box.height - 12 : y + 18}px`;
  };
  const hide = () => { $("tip").hidden = true; };
  element.addEventListener("pointermove", (e) => show(e.clientX, e.clientY));
  element.addEventListener("pointerleave", hide);
  element.addEventListener("focus", () => { const box = element.getBoundingClientRect(); show(box.x, box.bottom); });
  element.addEventListener("blur", hide);
  element.setAttribute("aria-label", `${title}: ${text}`);
  return element;
}

// ---- Choosing stations ----

class Stations {
  constructor(box) {
    this.box = box;
    this.name = box.dataset.name;
    this.chosen = [];
    this.found = [];
    this.active = 0;
    this.input = make("input", { id: this.name, type: "text", role: "combobox", "aria-expanded": "false", "aria-autocomplete": "list" });
    this.list = make("ul", { class: "suggestions", role: "listbox" });
    this.list.hidden = true;
    this.input.addEventListener("input", () => this.search());
    this.input.addEventListener("keydown", (e) => this.key(e));
    this.input.addEventListener("blur", () => setTimeout(() => this.close(), 150));
    this.show();
  }

  set(names) { this.chosen = [...names]; this.show(); }

  show() {
    const chips = this.chosen.map((name, i) => make("span", { class: "chip" }, name,
      make("button", { type: "button", "aria-label": `Remove ${name}`, text: "×", onclick: () => { this.chosen.splice(i, 1); this.show(); this.input.focus(); } })));
    this.input.placeholder = this.chosen.length ? "or …" : "Station";
    this.input.value = "";
    this.box.replaceChildren(...chips, this.input, this.list);
    this.close();
  }

  async search() {
    const text = this.input.value.trim();
    if (text.length < 2) return this.close();
    const found = await (await fetch(`api/stations?q=${encodeURIComponent(text)}`)).json();
    if (text !== this.input.value.trim()) return;
    this.found = found.filter((name) => !this.chosen.includes(name));
    this.active = 0;
    this.update();
  }

  update() {
    this.list.replaceChildren(...(this.found.length ? this.found.map((name, i) =>
      make("li", { role: "option", "aria-selected": String(i === this.active), text: name, onpointerdown: (e) => { e.preventDefault(); this.pick(name); } }))
      : [make("li", { text: "No station found" })]));
    this.list.hidden = false;
    this.input.setAttribute("aria-expanded", "true");
  }

  pick(name) { this.chosen.push(name); this.found = []; this.show(); this.input.focus(); }
  close() { this.list.hidden = true; this.input.setAttribute("aria-expanded", "false"); }

  key(e) {
    if (e.key === "Backspace" && !this.input.value && this.chosen.length) { this.chosen.pop(); this.show(); this.input.focus(); }
    if (e.key === "Escape") this.close();
    if (this.list.hidden || !this.found.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      this.active = (this.active + (e.key === "ArrowDown" ? 1 : -1) + this.found.length) % this.found.length;
      this.update();
    }
    if (e.key === "Enter" || e.key === "Tab") { if (e.key === "Enter") e.preventDefault(); this.pick(this.found[this.active]); }
  }
}

const places = Object.fromEntries([...document.querySelectorAll(".stations")].map((box) => [box.dataset.name, new Stations(box)]));

// ---- The question ----

const SIMPLE = ["by", "tolerance", "changes", "change", "goal", "trains"];

function readForm() {
  const wish = Object.fromEntries(SIMPLE.map((id) => [id, $(id).value]));
  wish.mode = document.querySelector("[name=mode]:checked").value;
  for (const name in places) wish[name] = [...places[name].chosen];
  wish.days = [...document.querySelectorAll("#days input:checked")].map((d) => d.value).join("");
  return wish;
}

function fillForm(wish) {
  for (const id of SIMPLE) $(id).value = wish[id];
  for (const name in places) places[name].set(wish[name]);
  document.querySelectorAll("#days input").forEach((d) => { d.checked = wish.days.includes(d.value); });
  document.querySelector(`[name=mode][value=${wish.mode === "leave" ? "leave" : "arrive"}]`).checked = true;
  showChangeTime();
}

const showChangeTime = () => { $("change-time").hidden = $("changes").value === "no"; };

// Remembered in this browser only
function remember(wish) { try { localStorage.setItem(STORE, JSON.stringify(wish)); } catch { /* private window */ } }
function recall() {
  try { const wish = JSON.parse(localStorage.getItem(STORE)); return wish && Array.isArray(wish.from) ? { ...FIRST, ...wish } : FIRST; } catch { return FIRST; }
}

// ---- Saved routes, in this browser only, too ----

const ROUTES = "trainodds-routes";

function savedRoutes() {
  try {
    const routes = JSON.parse(localStorage.getItem(ROUTES));
    return Array.isArray(routes) ? routes.filter((r) => r && typeof r.name === "string" && Array.isArray(r.wish?.from)) : [];
  } catch { return []; }
}

function storeRoutes(routes) {
  try { localStorage.setItem(ROUTES, JSON.stringify(routes)); } catch { problem("This browser doesn't allow saving routes."); }
  showRoutes();
}

const sameWish = (a, b) => Object.keys(FIRST).every((key) => String(a[key]) === String(b[key]));

function showRoutes() {
  const now = readForm();
  $("routes").replaceChildren(...savedRoutes().map((route, i) => {
    const current = sameWish({ ...FIRST, ...route.wish }, now);
    return make("span", { class: current ? "saved-route current" : "saved-route" },
      make("button", { type: "button", "aria-pressed": String(current), text: route.name, onclick: () => { fillForm({ ...FIRST, ...route.wish }); ask(); } }),
      make("button", { type: "button", "aria-label": `Delete ${route.name}`, title: "Delete", text: "×", onclick: () => storeRoutes(savedRoutes().filter((_, k) => k !== i)) }));
  }));
}

function saveRoute(name) {
  const routes = savedRoutes(), old = routes.findIndex((r) => r.name === name), route = { name, wish: readForm() };
  if (old < 0) routes.push(route); else routes[old] = route;
  storeRoutes(routes);
}

function problem(text) {
  $("problem").textContent = text;
  $("problem").hidden = !text;
}

async function fetchAnswer(wish, every) {
  const query = new URLSearchParams(every ? { every: "yes" } : {});
  for (const [name, value] of Object.entries(wish)) for (const v of [value].flat()) query.append(name, v);
  const reply = await fetch(`api/check?${query}`), content = await reply.json();
  if (!reply.ok) throw new Error(content.problem);
  return { ...content, by: wish.by, wish };
}

const problemText = (error) => (error instanceof TypeError ? "TrainOdds doesn't answer. Is it still running in the terminal?" : error.message);

async function ask() {
  const wish = readForm(), mine = ++latest;
  showRoutes();
  $("answer").classList.add("busy");
  problem("");
  try {
    const content = await fetchAnswer(wish, false);
    if (mine !== latest) return;
    remember(wish);
    answer = content;
    everyTrain = null;
    expanded = { earlier: 0, later: 0, day: false };
    chosen = answer.advice.take;
    showAnswer();
    $("answer").hidden = false;
  } catch (error) {
    if (mine !== latest) return;
    $("answer").hidden = true;
    problem(problemText(error));
  } finally {
    if (mine === latest) $("answer").classList.remove("busy");
  }
}

// ---- The answer ----

const changesAt = (o) => o.journey.legs.slice(0, -1).map((leg) => leg.goal);
const share = (o) => percent(o.estimate, o.counts.ok === o.days && o.days >= 100);
const label = (result) => {
  const minutes = { ok: answer.tolerance, late: answer.tolerance + 15 }[result];
  if (minutes === undefined) return "Later";
  return byTimetable() ? `Up to ${minutes} min late` : `There by ${clock(minutes)}`;
};

function showAnswer() {
  const { options, advice, leaving } = answer, best = options[advice.take], goal = Math.round(answer.goal * 100);
  answer.often = $("goal").selectedOptions[0].text;
  $("headline").textContent = `${advice.reached ? "Take" : "Your best chance is"} the ${best.leaves}`;
  const changes = changesAt(best);
  $("path").hidden = !changes.length;
  $("path").textContent = `Change in ${changes.join(" and ")}`;
  let text = leaving ? `No other train gets you there earlier once you count the real delays. The timetable says ${best.arrives}, but on ${answer.often} you would have arrived by ${best.sure_by}.`
    : `With it, you would have arrived in time on ${share(best)} of the days.`;
  if (!advice.reached) text += ` No train here reaches your ${goal}%.`;
  if (advice.later !== null && advice.reached) {
    const later = options[advice.later];
    text += ` Leaving at ${later.leaves} instead would save you ${duration(later.minute - best.minute)} a day (${duration(advice.minutes_a_week)} a week), but only works on ${Math.round(later.estimate * 100) >= goal ? "just under " : ""}${share(later)} of the days.`;
  } else if (advice.reached && !leaving) text += " There is no later train that would arrive in time.";
  $("reason").textContent = text;
  showOptions();
  showDetails();
}

// ---- The list of trains ----

const expandedAtAll = () => expanded.day || expanded.earlier > 0 || expanded.later > 0;
// The short list is about your time, the longer one compares every train with its own timetable
const view = () => (expandedAtAll() ? everyTrain : answer);

async function expand(change) {
  const buttons = [$("earlier"), $("later"), $("whole-day")], mine = latest, before = view().options[chosen];
  if (!everyTrain) {
    buttons.forEach((b) => { b.disabled = true; });
    $("whole-day").textContent = "Calculating …";
    try {
      const found = await fetchAnswer(answer.wish, true);
      if (mine !== latest) return;
      everyTrain = found;
    } catch (error) {
      if (mine === latest) problem(problemText(error));
      return;
    } finally {
      buttons.forEach((b) => { b.disabled = false; });
      if (mine === latest) showOptions();
    }
  }
  Object.assign(expanded, change);
  const same = view().options.findIndex((o) => o.minute === before.minute && o.due === before.due);
  chosen = same < 0 ? answer.advice.take : same;
  showOptions();
  showDetails();
}

function showOptions() {
  const open = expandedAtAll(), { options, leaving } = view(), all = options.map((o, i) => i);
  let shown = all, more = { earlier: true, later: true };
  if (open) {
    const first = options.findIndex((o) => o.fits), last = options.findLastIndex((o) => o.fits), quick = all.filter((i) => !options[i].slower && !options[i].fits);
    const earlier = quick.filter((i) => i < first), later = quick.filter((i) => i > last);
    const near = new Set([...earlier.slice(Math.max(earlier.length - expanded.earlier, 0)), ...later.slice(0, expanded.later)]);
    shown = all.filter((i) => expanded.day || options[i].fits || near.has(i) || i === chosen);
    more = { earlier: !expanded.day && expanded.earlier < earlier.length, later: !expanded.day && expanded.later < later.length };
  }
  $("legend").replaceChildren(...RESULTS.map((r) => make("span", {}, make("i", { class: r }), label(r))));
  $("options").replaceChildren(
    make("div", { class: "option head" }, ...["Timetable", "Train", "Real arrival", leaving ? "On time" : "In time", "Usual delay", `On ${answer.often}`].map((t) => make("span", { text: t }))),
    ...shown.flatMap((i) => optionRow(options[i], i)));
  $("earlier").hidden = !more.earlier;
  $("later").hidden = !more.later;
  $("whole-day").textContent = open ? "Show fewer" : "Whole day";
  $("list-note").textContent = `${open && !answer.leaving ? "Each train compared with its own timetable, not with your time. " : ""}Click a train to see its days.`;
  $("day-note").hidden = !expanded.day;
  $("day-note").textContent = `${plural(options.length, "connection")} a day. "Slower" means that another train leaves later and still arrives earlier.`;
}

function bar(row, what) {
  const all = total(row);
  const parts = RESULTS.filter((r) => row[r]).map((r) => make("i", { class: r, style: `flex:${row[r]} 1 0` }));
  return tip(make("div", { class: "bar", role: "img" }, ...parts), what, RESULTS.map((r) => `${label(r)}: ${row[r]} of ${plural(all, "day")}`).join("\n"));
}

function optionRow(o, i) {
  const best = answer.options[answer.advice.take], changes = changesAt(o), open = i === chosen;
  const select = (e) => {
    chosen = i;
    document.querySelectorAll("button.option").forEach((row) => row.setAttribute("aria-pressed", String(row === e.currentTarget)));
    document.querySelector(".journey").remove();
    e.currentTarget.after(journey(o));
    showDetails();
  };
  const row = make("button", { type: "button", class: "option", "aria-pressed": String(open), onclick: select },
    make("b", { text: `${o.leaves} – ${o.arrives}` }),
    make("span", { class: "names" }, changes.length ? plural(changes.length, "change") : o.trains[0], changes.length ? make("small", { text: changes.join(", ") }) : null),
    bar(o.counts, `The ${o.leaves}`),
    make("span", { class: "share", text: share(o) }),
    make("span", { class: "delay", text: o.typical > 0 ? `+${duration(o.typical)}` : "none" }), make("span", { class: "share", text: `by ${o.sure_by}` }),
    o.minute === best.minute && o.due === best.due ? make("span", { class: "badge", text: "Take this" }) : o.few ? make("span", { class: "badge plain", text: `${o.days} days` })
        : o.slower ? make("span", { class: "badge plain", text: "slower" }) : null);
  return open ? [row, journey(o)] : [row];
}

// ---- One journey, train by train ----

const between = (from, to) => { const [a, b] = [from, to].map((t) => +t.slice(0, 2) * 60 + +t.slice(3)); return (b - a + 1440) % 1440; };

function strip(parts, what) {
  const all = parts.reduce((sum, p) => sum + p.days, 0);
  return tip(make("div", { class: "bar", role: "img" }, ...parts.filter((p) => p.days).map((p) => make("i", { class: p.kind, style: `flex:${p.days} 1 0` }))),
    what, parts.map((p) => `${p.text}: ${p.days} of ${plural(all, "day")}`).join("\n"));
}

function journey(o) {
  const { legs, changes } = o.journey, steps = [];
  const point = (time, place) => make("div", { class: "step point" }, make("b", { text: time }), make("strong", { text: place }));
  legs.forEach((leg, i) => {
    if (i) {
      const c = changes[i - 1], wait = between(legs[i - 1].arr, leg.dep);
      steps.push(make("div", { class: "step change" }, make("span", { text: "⇄" }), make("span", { text: `${duration(wait)} to change` }),
        strip([{ kind: "ok", days: c.works, text: "Works" }, { kind: "very", days: c.too_late, text: `${legs[i - 1].train} too late or cancelled` }, { kind: "very", days: c.cancelled, text: `${leg.train} cancelled` }], `Change in ${leg.start}`),
        make("span", { class: "result" }, make("b", { text: percent(c.works / o.days, c.works === o.days) }), " make it")));
    }
    // A direct train already has its numbers in the list
    const punctual = changes.length ? [
      strip([{ kind: "ok", days: leg.counts.ok, text: `Up to ${answer.tolerance} min late` }, { kind: "late", days: leg.counts.late, text: `Up to ${answer.tolerance + 15} min late` }, { kind: "very", days: leg.counts.very, text: "Later or cancelled" }], leg.train),
      make("span", { class: "result" }, make("b", { text: percent(leg.counts.ok / o.days, leg.counts.ok === o.days) }), " on time")] : [];
    steps.push(point(leg.dep, leg.start),
      make("div", { class: "step ride" }, make("i"), make("span", { text: leg.train }), ...punctual),
      point(leg.arr, leg.goal));
  });
  return make("div", { class: "journey" }, changes.length ? make("p", { class: "verdict", text: verdict(o) }) : null, ...steps, bahnLink(o));
}

// Says which part of the journey fails most often
function verdict(o) {
  const { legs, changes } = o.journey, worst = changes.reduce((a, c, i) => (c.works < changes[a].works ? i : a), 0), c = changes[worst], place = legs[worst].goal;
  const works = c.works / o.days, often = percent(1 - works);
  if (works >= 0.9) return changes.length > 1 ? `Every change works on at least ${percent(works)} of the days.` : `The change in ${place} works on ${percent(works, c.works === o.days)} of the days.`;
  const reason = c.too_late >= c.cancelled ? `the ${legs[worst].train} is too late or cancelled` : `the ${legs[worst + 1].train} is cancelled`;
  const still = !byTimetable() && o.estimate >= answer.goal ? ` Even then, the next train is usually early enough: you arrive in time on ${share(o)} of the days.` : "";
  return `Weak point: the change in ${place}. On ${often} of the days it doesn't work, mostly because ${reason}.${still}`;
}

// bahn.de only understands its own station numbers
function bahnLink(o) {
  const { legs } = o.journey, places = [legs[0].start, legs.at(-1).goal], numbers = places.map((place) => answer.numbers[place]);
  if (!numbers.every(Boolean)) return null;
  const day = new Date(), time = day.toTimeString().slice(0, 5);
  if (time >= o.leaves) day.setDate(day.getDate() + 1);
  while (!answer.wish.days.includes(String((day.getDay() + 6) % 7))) day.setDate(day.getDate() + 1);
  const date = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
  const [from, to] = places.map((place, i) => `A=1@O=${place}@L=${numbers[i]}@`);
  const query = { sts: "true", so: places[0], zo: places[1], kl: 2, r: "13:16:KLASSENLOS:1", soid: from, zoid: to, sot: "ST", zot: "ST",
    soei: numbers[0], zoei: numbers[1], hd: `${date}T${o.leaves}:00`, hza: "D", ar: "false", s: "true", d: "false", fm: "false", bp: "false" };
  const address = Object.entries(query).map(([name, value]) => `${name}=${encodeURIComponent(value)}`).join("&");
  const link = make("a", { class: "bahn", href: `https://www.bahn.de/buchung/fahrplan/suche#${address}`, target: "_blank", rel: "noopener noreferrer",
    text: `See ${dateText(date)}, ${o.leaves} on bahn.de ↗` });
  return $("changed").hidden ? link : make("div", {}, link, make("p", { class: "soft", text: "bahn.de already has the new timetable, so this connection may have other times there or may be gone." }));
}

function tile(name, value, note) {
  return make("div", { class: "tile" }, make("span", { class: "soft", text: name }), make("strong", { text: value }), make("span", { class: "soft", text: note }));
}

const byTimetable = () => view().leaving;

function showDetails() {
  const o = view().options[chosen], bad = o.days - o.counts.ok;
  $("chosen").textContent = `The ${o.leaves} in detail`;
  $("chosen-note").hidden = !o.slower;
  const why = [["cancelled", "cancelled"], ["missed", "missed connection"], ["delay", "just late"]].filter(([k]) => o.reasons[k]).map(([k, t]) => `${o.reasons[k]} × ${t}`).join(", ");
  $("tiles").replaceChildren(
    tile(byTimetable() ? "Arrived on time" : "Arrived in time", share(o),
      `${o.counts.ok} of ${plural(o.days, "day")}${o.few && o.model !== null ? `, similar trains: ${percent(o.model)}` : ""}. Probably between ${percent(o.low)} and ${percent(o.high)}`),
    tile("When it goes wrong", o.when_bad === null ? "–" : `${duration(o.when_bad)} late`, bad ? `typically. ${why}` : "It never did"),
    tile("Cancelled", plural(o.cancelled, "day"), `of ${o.days}. Then you take the next train`),
    ...(o.journey.changes.length ? [tile("Missed connection", plural(o.missed, "day"), `of ${o.days}`)] : []),
    tile("Behind the timetable", duration(Math.max(o.typical, 0)), `typically. On 1 of 10 days ${duration(Math.max(o.one_in_ten, 0))} or more`));
  showSpread(o);
  showYesterday(o);
  showGroup("weekdays", o.weekdays, (key) => DAYS[key], (key) => `On ${LONG_DAYS[key]}`);
  showGroup("months", o.months, monthText, monthText);
  if (o.lately?.real) {
    const { recent, before, days } = o.lately;
    $("months-note").textContent = `It got ${recent > before ? "better" : "worse"}: on time on ${percent(recent)} of the last ${days} days, ${percent(before)} before that.${recent < before ? " Such phases usually pass." : ""}`;
  }
  showCalendar(o);
  showWorst(o);
}

// ---- Charts ----

function showSpread(o) {
  const STEP = 5, W = 480, H = 190, BASE = 160, TOP = 16;
  $("spread-title").textContent = byTimetable() ? "How late did you arrive?" : "When did you arrive?";
  const value = (d) => d.late, all = o.log.map(value), edge = answer.tolerance;
  // Columns are lined up with the end of the tolerated delay, so each has a single colour
  const low = Math.max(Math.floor((Math.min(...all) - edge - 1) / STEP), -12), high = Math.max(low + 8, Math.min(Math.ceil((Math.max(...all) - edge) / STEP), 12));
  const columns = Array.from({ length: high - low }, (_, i) => ({ from: low + i, days: 0 }));
  for (const late of all) columns[Math.max(0, Math.min(Math.ceil((late - edge) / STEP) - 1 - low, columns.length - 1))].days++;
  const most = Math.max(...columns.map((c) => c.days)), slot = W / columns.length, wide = Math.min(slot - 2, 24);
  const svg = draw("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": "Days by arrival" });
  const say = (m) => (byTimetable() ? `${m > 0 ? "+" : ""}${m}` : clock(m));
  columns.forEach((c, i) => {
    const start = c.from * STEP + edge, end = start + STEP, kind = end <= edge ? "ok" : end <= edge + 15 ? "late" : "very";
    const height = c.days ? Math.max((c.days / most) * (BASE - TOP), 2) : 0, x = i * slot + (slot - wide) / 2, round = Math.min(4, height);
    const first = i === 0 && Math.min(...all) <= start, last = i === columns.length - 1 && Math.max(...all) > end;
    const group = draw("g", { tabindex: c.days ? 0 : -1, role: "img" });
    if (height) group.append(draw("path", { class: `mark ${kind}`, d: `M${x} ${BASE}v${-(height - round)}q0 ${-round} ${round} ${-round}h${wide - 2 * round}q${round} 0 ${round} ${round}v${height - round}z` }));
    group.append(draw("rect", { class: "hit", x: i * slot, y: 0, width: slot, height: BASE }));
    const between = first ? `${say(end)} or earlier` : last ? `After ${say(start)}` : `${say(start + 1)} to ${say(end)}`;
    tip(group, plural(c.days, "day"), byTimetable() ? `${between} minutes` : between);
    svg.append(group);
    if (c.days === most) svg.append(draw("text", { x: x + wide / 2, y: BASE - height - 5, "text-anchor": "middle", text: c.days }));
    if (i % Math.ceil(columns.length / 6) === 0) svg.append(draw("text", { x: i * slot, y: BASE + 17, "text-anchor": i ? "middle" : "start", text: say(start) }));
  });
  svg.append(draw("line", { class: "axis", x1: 0, x2: W, y1: BASE + 0.5, y2: BASE + 0.5 }));
  const limit = -low * slot;
  if (limit > 0 && limit < W) {
    svg.append(draw("line", { class: "limit", x1: limit, x2: limit, y1: 0, y2: BASE }));
    const right = limit < W * 0.7;
    svg.append(draw("text", { x: limit + (right ? 6 : -6), y: 10, "text-anchor": right ? "start" : "end", text: byTimetable() ? `Acceptable: +${edge}` : `Acceptable: ${clock(edge)}` }));
  }
  $("spread-note").textContent = byTimetable() ? "Minutes after the planned arrival, number of days" : `Number of days in steps of ${STEP} minutes`;
  $("spread").replaceChildren(svg);
}

function clock(after) {
  const [h, m] = answer.by.split(":").map(Number), t = (h * 60 + m + after + 2880) % 1440;
  return `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
}

function showYesterday(o) {
  const y = o.yesterday;
  if (!y.bad_days || y.after_good === null) { $("yesterday").textContent = ""; return; }
  const verdict = y.real ? "So yesterday does tell you something: trouble often lasts longer than one day."
    : y.bad_days < 10 ? "That's too few bad days to tell if one brings the next." : "The difference can be chance, so yesterday doesn't tell you much.";
  $("yesterday").textContent = `After a bad day, the next one was bad again in ${percent(y.after_bad)} of the cases, after a good day in ${percent(y.after_good)}. ${verdict}`;
}

function showGroup(id, group, short, long) {
  $(`${id}-note`).textContent = group.real ? "The differences are real: too large for mere chance." : "These differences can be mere chance.";
  $(id).replaceChildren(...group.rows.map((row) => make("div", { class: "row" },
    make("span", { text: short(row.key) }), bar(row, long(row.key)), make("span", { text: percent(row.ok / total(row), row.ok === total(row)) }))));
}

function dayText(d) {
  const parts = [d.late <= 0 && !byTimetable() ? (d.late ? `${duration(-d.late)} before your time` : "just in time") : d.late > 0 ? `${duration(d.late)} late` : "as planned"];
  if (d.cancelled) parts.push("your train was cancelled");
  if (d.missed) parts.push("the connection didn't work");
  return `${parts.join(", ")}\n${rideText(d)}`;
}
const rideText = (d) => (d.ride.length ? d.ride.map((r) => `${r.train}: ${r.dep}${r.dep_real !== r.dep ? ` (${r.dep_real})` : ""} – ${r.arr}${r.arr_real !== r.arr ? ` (${r.arr_real})` : ""}`).join("\n") : "No other train for hours");

function showCalendar(o) {
  const byDate = new Map(o.log.map((d) => [d.date, d]));
  $("calendar").replaceChildren(...answer.months.map((month) => {
    const [year, m] = month.split("-").map(Number), cells = [];
    for (let i = 0; i < (new Date(year, m - 1, 1).getDay() + 6) % 7; i++) cells.push(make("i", { class: "blank" }));
    for (let day = 1; day <= new Date(year, m, 0).getDate(); day++) {
      const date = `${month}-${String(day).padStart(2, "0")}`, d = byDate.get(date);
      cells.push(d ? tip(make("i", { class: d.result, tabindex: d.result === "ok" ? -1 : 0, role: "img" }), dateText(date), dayText(d)) : make("i", { class: "none" }));
    }
    return make("div", { class: "month" }, monthText(month), make("div", {}, ...cells));
  }));
}

function showWorst(o) {
  const worst = o.log.filter((d) => d.result !== "ok").sort((a, b) => b.late - a.late).slice(0, 10);
  if (!worst.length) return $("worst").replaceChildren(make("p", { class: "soft", text: "There weren't any." }));
  const cause = (d) => (d.cancelled ? "Cancelled" : d.missed ? "Missed connection" : "Late");
  $("worst").replaceChildren(make("table", {},
    make("thead", {}, make("tr", {}, ...["Day", "Too late by", "Why", "What you'd have taken (actual time)"].map((t) => make("th", { text: t })))),
    make("tbody", {}, ...worst.map((d) => make("tr", {}, make("td", { class: "number", text: dateText(d.date) }), make("td", { class: "number", text: duration(d.late) }),
      make("td", { text: cause(d) }), make("td", { text: rideText(d).replaceAll("\n", ", then ") }))))));
}

// ---- New timetable ----

// Every year on the Sunday after the second Saturday in December
function timetableChange(year) {
  const weekday = new Date(year, 11, 1).getDay();
  return new Date(year, 11, 1 + ((6 - weekday) % 7) + 7 + 1);
}

function showChange(lastMonth) {
  const [year, month] = lastMonth.split("-").map(Number), end = new Date(year, month, 0), today = new Date();
  const change = [year, year + 1].map(timetableChange).find((d) => d > end && d <= today);
  $("changed").hidden = !change;
  if (change) $("changed").textContent = `There has been a new timetable since ${change.getDate()} December ${change.getFullYear()}, but the data is older. Check whether your train still leaves at the same time.`;
}

// ---- Info ----

const row = (tag, cells) => make("tr", {}, ...cells.map((t) => make(tag, { text: t })));

function showBacktest(test) {
  if (!test) return;
  const exact = (share) => `${(share * 100).toFixed(1)}%`, often = (goal) => [...$("goal").options].find((o) => +o.value === goal)?.text ?? percent(goal);
  $("backtest").replaceChildren(
    make("h3", { text: "Does the advice come true?" }),
    make("p", { text: `For ${test.routes.toLocaleString("en")} random direct routes, the app gave its advice without knowing ${test.tested_on.map(monthText).join(" and ")}. This is what happened in these months:` }),
    make("table", {}, make("thead", {}, row("th", ["Reliability", "Arrival: promised", "in time", "Departure: there by the promised time"])),
      make("tbody", {}, ...test.arrive.map((a, i) => row("td", [often(a.goal), exact(a.said), exact(a.was), exact(test.leave[i].was)])))));
}

function showReport(report) {
  if (!report) return;
  $("report").replaceChildren(
    make("p", { text: `Tested on ${report.tested_on.map(monthText).join(" and ")}, with trains and months the model had never seen. Lower is better (Brier score):` }),
    make("table", {}, make("thead", {}, row("th", ["Days to go by", "Counting only", "Model only", "Both"])),
      make("tbody", {}, ...report.comparison.map((c) => row("td", [c.days, c.counting.toFixed(3), c.model.toFixed(3), c.both.toFixed(3)])))),
    make("p", { text: "So the model helps as long as there are only a few days. After about a hundred, counting is just as good." }));
}

// ---- Start ----

$("days").append(...DAYS.map((day, i) => make("label", {}, make("input", { type: "checkbox", value: i, "aria-label": LONG_DAYS[i] }), make("span", { text: day.slice(0, 2) }))));
$("question").addEventListener("submit", (e) => {
  e.preventDefault();
  const typed = Object.values(places).find((place) => place.input.value.trim());
  if (!typed) return ask();
  problem(`Please pick a station from the list for "${typed.input.value.trim()}".`);
  typed.input.focus();
});
// The answer on show belongs to the old question until "Check" is pressed
const outdated = () => { $("answer").classList.add("busy"); showRoutes(); };
$("question").addEventListener("input", outdated);
$("question").addEventListener("click", (e) => { if (e.target.closest("#swap, .chip button")) outdated(); });
$("changes").addEventListener("change", showChangeTime);
$("swap").addEventListener("click", () => { const [a, b] = [places.from.chosen, places.to.chosen]; places.from.set(b); places.to.set(a); });
$("earlier").addEventListener("click", () => expand({ earlier: expanded.earlier + MORE }));
$("later").addEventListener("click", () => expand({ later: expanded.later + MORE }));
$("whole-day").addEventListener("click", () => {
  const open = expanded.day || expanded.earlier || expanded.later;
  expand(open ? { earlier: 0, later: 0, day: false } : { day: true });
});
$("save").addEventListener("click", () => {
  if (!places.from.chosen.length || !places.to.chosen.length) return problem("Please choose where you start and where you want to go.");
  $("route-name").value = "";
  $("same-name").hidden = true;
  $("name-route").showModal();
});
$("route-name").addEventListener("input", () => { $("same-name").hidden = !savedRoutes().some((r) => r.name === $("route-name").value.trim()); });
$("cancel-name").addEventListener("click", () => $("name-route").close());
$("name-form").addEventListener("submit", (e) => {
  const name = $("route-name").value.trim();
  if (name) saveRoute(name); else e.preventDefault();
});
$("open-info").addEventListener("click", () => $("info").showModal());
$("info").addEventListener("click", (e) => { if (e.target === $("info")) $("info").close(); });

fetch("api/about").then((r) => r.json()).then((about) => {
  $("demo").hidden = !about.demo;
  $("period").textContent = `Data from ${monthText(about.months[0])} to ${monthText(about.months.at(-1))}.`;
  showReport(about.report);
  showBacktest(about.backtest);
  showChange(about.months.at(-1));
}).catch(() => {});
fillForm(recall());
ask();
