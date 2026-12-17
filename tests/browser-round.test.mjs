import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../browser/round.mjs", import.meta.url), "utf8");
const html = readFileSync(new URL("../browser/index.html", import.meta.url), "utf8");
const origin = "http://localhost:8000";
const root = "/api/v1/rounds";
const player = "<b>Player</b>";
const roundId = "opaque-round-fixture";
const startReply = { roundId, totalQuestions: 5 };
const choiceId = "choice-c";
const score = { correctCount: 3, totalQuestions: 5 };
const question = (n) => ({
  state: "active",
  questionNumber: n,
  totalQuestions: 5,
  questionId: `q:${n}`,
  prompt: `<em>Prompt ${n}</em>`,
  choices: ["a", "b", "c", "d"].map((id) => ({
    choiceId: `choice-${id}`, text: `<img src="${id}">`,
  })),
});

// Minimal DOM for driving UI events without packages or launching an API.
class Element {
  constructor(hidden = false) {
    this.hidden = hidden;
    this.children = [];
    this.events = new Map();
  }
  addEventListener(type, callback) { this.events.set(type, callback); }
  fire(type) { return this.events.get(type)({ preventDefault() {} }); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  querySelector() { return this.children.map((label) => label.children[0]).find((radio) => radio.checked); }
  focus() {}
  set innerHTML(_) { throw new Error("Render player content as text, not markup"); }
}

function harness(t, base = "") {
  const nodes = Object.fromEntries([...html.matchAll(/<[^<>]+ id="([^"]+)"[^<>]*>/g)]
    .map(([tag, id]) => [id, new Element(/\shidden\b/.test(tag))]));
  const queue = [];
  const unexpected = [];
  const calls = [];
  nodes.setup.reset = () => { nodes["display-name"].value = nodes.difficulty.value = ""; };
  const forbidden = () => { throw new Error("Round state must not access persistent storage"); };
  const context = {
    document: {
      getElementById: (id) => nodes[id],
      querySelector: () => ({ content: base }),
      createElement: () => new Element(),
      get cookie() { return forbidden(); },
      set cookie(_) { forbidden(); },
    },
    location: { origin },
    get localStorage() { return forbidden(); },
    get sessionStorage() { return forbidden(); },
    get indexedDB() { return forbidden(); },
    URL,
    fetch: async (url, options) => {
      calls.push({
        url, method: options.method, round: options.headers["X-Round-ID"],
        data: options.body && JSON.parse(options.body), cache: options.cache,
      });
      if (!queue.length) {
        unexpected.push(url);
        throw new Error("Unexpected request");
      }
      const { payload, status } = queue.shift();
      const value = await payload;
      if (value instanceof Error) throw value;
      return new Response(JSON.stringify(value), { status });
    },
  };
  vm.runInNewContext(source, context);
  t.after(() => {
    assert.equal(queue.length, 0, "all expected fetch responses used");
    assert.deepEqual(unexpected, [], "no unexpected fetch calls");
    assert.ok(calls.every(({ cache }) => cache === "no-store"));
  });
  const reply = (payload, status = 200) => queue.push({ payload, status });
  function start(name = player, difficulty = "medium") {
    nodes["display-name"].value = name;
    nodes.difficulty.value = difficulty;
    return nodes.setup.fire("submit");
  }
  function answer() {
    nodes.choices.children[2].children[0].checked = true;
    nodes.choices.fire("change");
    return nodes.question.fire("submit");
  }
  return {
    nodes, calls, reply, start, answer,
    error: (code, status) => reply({ code, message: "<strong>Do not render</strong>" }, status),
    drop: () => reply(new TypeError("fetch interrupted")),
    retry: () => nodes.retry.fire("click"),
    async openRound(n = 1) {
      reply(startReply, 201);
      reply(question(n));
      await start();
    },
  };
}

test("validates setup, plays five questions with one PUT and read per answer, and replays fresh", async (t) => {
  const game = harness(t);
  const { calls, nodes } = game;
  for (const [name, difficulty] of [["  ", "easy"], ["x".repeat(41), "hard"], ["Name", "other"]]) {
    await game.start(name, difficulty);
    assert.match(nodes.status.textContent, /display name.*difficulty/);
  }
  assert.equal(calls.length, 0);
  game.reply(startReply, 201);
  game.reply(question(1));
  await game.start(`  ${player}  `, "hard");
  assert.deepEqual(calls[0], {
    url: origin + root, method: "POST", round: undefined,
    data: { displayName: player, difficulty: "hard" }, cache: "no-store",
  });
  for (let n = 1; n <= 5; n++) {
    assert.equal(nodes.setup.hidden, true);
    assert.equal(nodes.question.hidden, false);
    assert.equal(nodes.result.hidden, true);
    assert.equal(nodes.progress.textContent, `Question ${n} of 5`);
    assert.equal(nodes.prompt.textContent, question(n).prompt);
    assert.equal(nodes.choices.children.length, 4);
    assert.equal(nodes.choices.children[2].children[1].textContent, question(n).choices[2].text);
    assert.equal(nodes["submit-answer"].disabled, true);
    game.reply({ questionId: question(n).questionId, answeredCount: n, state: n === 5 ? "complete" : "active" });
    game.reply(n === 5 ? { state: "complete" } : question(n + 1));
    if (n === 5) game.reply(score);
    await game.answer();
  }
  assert.equal(nodes.result.hidden, false);
  assert.equal(nodes.question.hidden, true);
  assert.equal(nodes.score.textContent, `${player}, you scored 3 out of 5.`);
  assert.deepEqual(calls.map(({ method, url }) => [method, url.slice(origin.length)]), [
    ["POST", root], ["GET", `${root}/current-question`],
    ...Array.from({ length: 5 }, (_, i) => [
      ["PUT", `${root}/answers/q%3A${i + 1}`], ["GET", `${root}/current-question`],
    ]).flat(),
    ["GET", `${root}/result`],
  ]);
  assert.ok(calls.slice(1).every(({ round, url }) => round === roundId && !url.includes(roundId)));
  assert.ok(calls.filter(({ method }) => method === "PUT").every(({ data }) => data.choiceId === choiceId));
  nodes.replay.fire("click");
  assert.equal(nodes.setup.hidden, false);
  assert.equal(nodes["display-name"].value, "");
  assert.equal(nodes.score.textContent, "");
  assert.equal(calls.length, 13);
  game.reply({ ...startReply, roundId: "fresh-round" }, 201);
  game.reply(question(1));
  await game.start(player, "easy");
  assert.equal(calls.at(-2).round, undefined);
  assert.equal(calls.at(-1).round, "fresh-round");
});

test("configured API base works and a lost start needs an explicit fresh POST", async (t) => {
  const game = harness(t, "http://127.0.0.1:9000/relay/");
  let release;
  game.reply(new Promise((resolve) => { release = resolve; }), 201);
  const beginning = game.start();
  assert.equal(game.nodes.start.disabled, true);
  await game.nodes.setup.fire("submit");
  release(new TypeError("start response lost"));
  await beginning;
  assert.equal(game.calls.length, 1);
  assert.equal(game.calls[0].url, "http://127.0.0.1:9000/relay" + root);
  assert.equal(game.nodes.start.textContent, "Start fresh");
  assert.equal(game.nodes.setup.hidden, false);
  game.reply(startReply, 201);
  game.reply(question(1));
  await game.nodes.setup.fire("submit");
  assert.equal(game.calls.filter(({ method }) => method === "POST").length, 2);
});

test("lost final PUT retains selection; duplicate actions are ignored and retry reads current state", async (t) => {
  const game = harness(t);
  await game.openRound(5);
  let release;
  game.reply(new Promise((resolve) => { release = resolve; }));
  const submitting = game.answer();
  assert.equal(game.nodes["answer-fields"].disabled, true);
  await game.nodes.question.fire("submit");
  release(new TypeError("answer response lost"));
  await submitting;
  assert.equal(game.nodes.status.textContent, "The answer could not be confirmed. Retry the same answer.");
  assert.equal(game.nodes.choices.querySelector().value, choiceId);
  assert.equal(game.nodes.progress.textContent, "Question 5 of 5");
  await game.nodes.question.fire("submit");
  assert.equal(game.calls.length, 3);

  game.reply({ questionId: "q:5", answeredCount: 5, state: "complete" });
  game.reply({ state: "complete" });
  game.drop();
  await game.retry();
  assert.deepEqual(game.calls[2], game.calls[3]);
  assert.deepEqual(game.calls.slice(4).map(({ url }) => url), [
    origin + root + "/current-question", origin + root + "/result",
  ]);
  assert.equal(game.nodes.question.hidden, false);
  assert.equal(game.nodes["submit-answer"].disabled, true);
  game.reply(score);
  await game.retry();
  assert.equal(game.calls.at(-1).url, origin + root + "/result");
  assert.equal(game.nodes.result.hidden, false);
});

test("an interrupted first read retries GET without starting a second round", async (t) => {
  const game = harness(t);
  game.reply(startReply, 201);
  game.drop();
  await game.start();
  assert.equal(game.nodes.start.disabled, true);
  game.reply(question(1));
  await game.retry();
  assert.deepEqual(game.calls[1], game.calls[2]);
  assert.equal(game.nodes.question.hidden, false);
});

test("if the read after an accepted answer fails, retry the read, not the answer", async (t) => {
  const game = harness(t);
  await game.openRound(2);
  game.reply({ questionId: "q:2", answeredCount: 2, state: "active" });
  game.drop();
  await game.answer();
  assert.equal(game.nodes.progress.textContent, "Question 2 of 5");
  assert.equal(game.nodes["submit-answer"].disabled, true);
  game.reply(question(4));
  await game.retry();
  assert.equal(game.nodes.progress.textContent, "Question 4 of 5");
  assert.deepEqual(game.calls[3], game.calls[4]);
  assert.equal(game.calls.filter(({ method }) => method === "PUT").length, 1);
});

for (const code of ["ANSWER_ALREADY_ACCEPTED", "QUESTION_NOT_CURRENT"]) {
  test(`${code} refreshes the current state without resubmitting`, async (t) => {
    const game = harness(t);
    await game.openRound();
    game.error(code, 409);
    game.reply(question(2));
    await game.answer();
    assert.equal(game.calls.length, 4);
    assert.equal(game.calls.at(-1).method, "GET");
    assert.equal(game.nodes.progress.textContent, "Question 2 of 5");
  });
}

test("ROUND_IN_PROGRESS reads the current question", async (t) => {
  const game = harness(t);
  game.reply(startReply, 201);
  game.reply({ state: "complete" });
  game.error("ROUND_IN_PROGRESS", 409);
  game.reply(question(4));
  await game.start();
  assert.equal(game.calls.at(-1).url, origin + root + "/current-question");
  assert.equal(game.nodes.progress.textContent, "Question 4 of 5");
});

test("INVALID_INPUT lets the player correct setup or the answer without advancing", async (t) => {
  const game = harness(t);
  game.error("INVALID_INPUT", 422);
  await game.start();
  assert.match(game.nodes.status.textContent, /Check your display name/);
  await game.openRound();
  game.error("INVALID_INPUT", 422);
  await game.answer();
  assert.equal(game.calls.at(-1).method, "PUT");
  assert.equal(game.nodes.progress.textContent, "Question 1 of 5");
  assert.equal(game.nodes.choices.querySelector(), undefined);
  assert.equal(game.nodes["answer-fields"].disabled, false);
  assert.match(game.nodes.status.textContent, /Choose an answer/);
});

test("ROUND_UNAVAILABLE during answer retry requires confirmation before setup", async (t) => {
  const game = harness(t);
  await game.openRound();
  game.drop();
  await game.answer();
  game.error("ROUND_UNAVAILABLE", 404);
  await game.retry();
  assert.equal(game.nodes.question.hidden, false);
  assert.equal(game.nodes.retry.hidden, true);
  assert.match(game.nodes.status.textContent, /expired or is no longer available/);
  game.nodes.restart.fire("click");
  assert.equal(game.nodes.setup.hidden, false);
  assert.equal(game.nodes.choices.children.length, 0);
  assert.equal(game.calls.length, 4);
});

for (const [code, status, message] of [
  ["BANK_UNAVAILABLE", 503, /bank is temporarily unavailable/],
  ["ROUND_CAPACITY_REACHED", 503, /Existing rounds are unaffected/],
  [null, 401, /Owner access/],
  [null, 403, /Owner access/],
]) {
  test(`${code ?? status} has a distinct setup recovery`, async (t) => {
    const game = harness(t);
    game.error(code, status);
    await game.start();
    assert.match(game.nodes.status.textContent, message);
    assert.equal(game.nodes.start.disabled, false);
    assert.equal(game.calls.length, 1);
  });
}
