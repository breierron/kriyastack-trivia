const byId = (id) => document.getElementById(id);
const ui = Object.fromEntries([
  "setup", "display-name", "display-name-error", "difficulty", "difficulty-error",
  "start", "start-label", "question", "progress", "progress-segments", "prompt",
  "choices", "answer-fields", "submit-answer", "result", "score", "replay",
  "score-intro", "score-count", "score-total", "score-summary",
  "status", "recovery", "retry", "restart",
].map((id) => [id, byId(id)]));

const difficulties = new Set(["easy", "medium", "hard"]);
const roundSize = 5;
const staleAnswer = new Set(["ANSWER_ALREADY_ACCEPTED", "QUESTION_NOT_CURRENT"]);
const accessError = "Owner access could not be established. Check access before retrying.";
let roundId;
let displayName;
let questionId;
let pendingAnswer;
let retryAction;
let busy = false;
let roundsUrl;

try {
  const configured = document.querySelector('meta[name="trivia-api-base"]').content.trim();
  const base = new URL(configured || location.origin, location.origin);
  if (!["http:", "https:"].includes(base.protocol) ||
      base.username || base.password || base.search || base.hash) {
    throw new Error("Invalid API base");
  }
  roundsUrl = `${base.href.replace(/\/+$/, "")}/api/v1/rounds`;
} catch {
  ui.status.textContent = "The trivia API address is invalid. Check the page configuration.";
}

class ApiError extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
    this.code = code;
  }
}

async function request(path, method = "GET", body) {
  const headers = { Accept: "application/json" };
  if (path) headers["X-Round-ID"] = roundId;
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(roundsUrl + path, {
    method, headers, body: body && JSON.stringify(body), cache: "no-store", redirect: "error",
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new ApiError(response.status, error?.code);
  }
  return response.json();
}

function selectedChoice() {
  return ui.choices.querySelector('input:checked');
}

function controls() {
  ui["display-name"].disabled = ui.difficulty.disabled = busy || Boolean(roundId);
  ui.start.disabled = busy || !roundsUrl || Boolean(roundId);
  ui["answer-fields"].disabled = busy || !ui.recovery.hidden;
  ui["submit-answer"].disabled = ui["answer-fields"].disabled || !selectedChoice();
  ui.retry.disabled = ui.restart.disabled = ui.replay.disabled = busy;
}

function show(view) {
  for (const screen of ["setup", "question", "result"]) ui[screen].hidden = screen !== view;
}

function clearRecovery() {
  retryAction = undefined;
  ui.status.textContent = "";
  ui.recovery.hidden = ui.retry.hidden = true;
}

function recover(message, action, label) {
  retryAction = action;
  ui.status.textContent = message;
  ui.recovery.hidden = false;
  ui.retry.hidden = !action;
  ui.retry.textContent = label;
}

function nameError(name) {
  if (!name) return "Enter a display name.";
  return [...name].length > 40 ? "Use 40 characters or fewer for your display name." : "";
}

function difficultyError(difficulty) {
  return difficulties.has(difficulty) ? "" : "Choose a difficulty.";
}

function setSetupError(fieldId, message) {
  const field = ui[fieldId];
  const errorId = `${fieldId}-error`;
  const error = ui[errorId];
  error.textContent = message;
  error.hidden = !message;
  if (message) {
    field.setAttribute("aria-invalid", "true");
    field.setAttribute("aria-describedby", errorId);
  } else {
    field.removeAttribute("aria-invalid");
    field.removeAttribute("aria-describedby");
  }
}

function recheckSetupError(fieldId, message) {
  const error = ui[`${fieldId}-error`];
  if (!error.hidden && error.textContent !== message) {
    setSetupError(fieldId, message);
    ui.status.textContent = "";
  }
}

function reset() {
  roundId = displayName = questionId = pendingAnswer = undefined;
  ui.setup.reset();
  setSetupError("display-name", "");
  setSetupError("difficulty", "");
  ui["start-label"].textContent = "Start round";
  ui.choices.replaceChildren();
  ui["progress-segments"].replaceChildren();
  for (const id of ["prompt", "progress", "score-intro", "score-count", "score-total", "score-summary"]) {
    ui[id].textContent = "";
  }
  clearRecovery();
  show("setup");
  controls();
  ui["display-name"].focus();
}

function unavailable(error) {
  if (error.status !== 404 || error.code !== "ROUND_UNAVAILABLE") return false;
  recover("This round has expired or is no longer available. Return to setup to start a new round.");
  return true;
}

function denied(error) {
  return error.status === 401 || error.status === 403;
}

async function run(action) {
  if (busy) return;
  busy = true;
  controls();
  ui.status.textContent = "Working…";
  try {
    await action();
  } finally {
    busy = false;
    controls();
  }
}

async function start(name, difficulty) {
  try {
    const created = await request("", "POST", { displayName: name, difficulty });
    if (typeof created.roundId !== "string" || !created.roundId || created.totalQuestions !== roundSize) {
      throw new Error("Invalid start response");
    }
    roundId = created.roundId;
    displayName = name;
  } catch (error) {
    if (error.status === 422 && error.code === "INVALID_INPUT") {
      ui.status.textContent = "Check your display name and difficulty, then try again.";
    } else if (error.status === 503 && error.code === "BANK_UNAVAILABLE") {
      ui.status.textContent = "The question bank is temporarily unavailable. Try starting again later.";
    } else if (error.status === 503 && error.code === "ROUND_CAPACITY_REACHED") {
      ui.status.textContent = "No new rounds can start right now. Existing rounds are unaffected. Try again later.";
    } else if (denied(error)) {
      ui.status.textContent = accessError;
    } else {
      ui.status.textContent = "The start could not be confirmed. Choose Start fresh to try a new round.";
      ui["start-label"].textContent = "Start fresh";
    }
    return;
  }
  await readCurrent();
}

function renderQuestion(state) {
  questionId = state.questionId;
  ui.progress.textContent = `Question ${state.questionNumber} of ${state.totalQuestions}`;
  ui["progress-segments"].replaceChildren(...Array.from({ length: roundSize }, (_, index) => {
    const segment = document.createElement("span");
    if (index < state.questionNumber) segment.className = "reached";
    return segment;
  }));
  ui.prompt.textContent = state.prompt;
  ui.choices.replaceChildren(...state.choices.map(({ choiceId, text }) => {
    const label = document.createElement("label");
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "choice";
    radio.value = choiceId;
    const caption = document.createElement("span");
    caption.textContent = text;
    label.append(radio, caption);
    return label;
  }));
  clearRecovery();
  show("question");
  ui.progress.focus();
}

async function readCurrent(afterEarlyResult = false) {
  try {
    const state = await request("/current-question");
    if (state.state === "active") {
      renderQuestion(state);
      return;
    }
    if (state.state !== "complete" || afterEarlyResult) throw new Error("Unexpected round state");
  } catch (error) {
    if (!unavailable(error)) {
      recover(denied(error) ? accessError : "Could not read the round. Try reading it again.",
        readCurrent, "Retry reading round");
    }
    return;
  }
  await readResult();
}

async function readResult() {
  try {
    const result = await request("/result");
    ui["score-intro"].textContent = `Here’s your score, ${displayName}.`;
    ui["score-count"].textContent = result.correctCount;
    ui["score-total"].textContent = ` / ${result.totalQuestions}`;
    ui["score-summary"].textContent = `${result.correctCount} out of ${result.totalQuestions} questions correct.`;
    ui.choices.replaceChildren();
    clearRecovery();
    show("result");
    ui.score.focus();
  } catch (error) {
    if (error.status === 409 && error.code === "ROUND_IN_PROGRESS") {
      await readCurrent(true);
    } else if (!unavailable(error)) {
      recover(denied(error) ? accessError : "Could not read the score. Try reading it again.",
        readResult, "Retry reading score");
    }
  }
}

async function sendAnswer() {
  try {
    const { id, choiceId } = pendingAnswer;
    await request(`/answers/${encodeURIComponent(id)}`, "PUT", { choiceId });
  } catch (error) {
    if (error.status === 422 && error.code === "INVALID_INPUT") {
      pendingAnswer = undefined;
      selectedChoice().checked = false;
      clearRecovery();
      ui.status.textContent = "That answer was not accepted. Choose an answer and try again.";
      return;
    }
    if (!(error.status === 409 && staleAnswer.has(error.code))) {
      if (!unavailable(error)) {
        recover(denied(error) ? accessError : "The answer could not be confirmed. Retry the same answer.",
          sendAnswer, "Retry answer");
      }
      return;
    }
  }
  // The receipt can be a replay of an older state. Always read current state.
  pendingAnswer = undefined;
  await readCurrent();
}

ui.setup.addEventListener("submit", (event) => {
  event.preventDefault();
  if (busy || ui.start.disabled || ui.setup.hidden) return;
  const name = ui["display-name"].value.trim();
  const difficulty = ui.difficulty.value;
  const nameMessage = nameError(name);
  const difficultyMessage = difficultyError(difficulty);
  setSetupError("display-name", nameMessage);
  setSetupError("difficulty", difficultyMessage);
  if (nameMessage || difficultyMessage) {
    const firstInvalid = nameMessage ? ui["display-name"] : ui.difficulty;
    if (document.activeElement === firstInvalid) {
      // A description change on an already-focused control may go unannounced.
      ui.status.textContent = [nameMessage, difficultyMessage].filter(Boolean).join(" ");
    } else {
      ui.status.textContent = "";
      firstInvalid.focus();
    }
    return;
  }
  return run(() => start(name, difficulty));
});

// Before the first invalid submit, let players fill in the form without errors.
ui["display-name"].addEventListener("input", () => {
  recheckSetupError("display-name", nameError(ui["display-name"].value.trim()));
});
ui.difficulty.addEventListener("change", () => {
  recheckSetupError("difficulty", difficultyError(ui.difficulty.value));
});

ui.choices.addEventListener("change", controls);
ui.question.addEventListener("submit", (event) => {
  event.preventDefault();
  if (busy || ui.question.hidden || ui["submit-answer"].disabled) return;
  pendingAnswer = { id: questionId, choiceId: selectedChoice().value };
  return run(sendAnswer);
});

ui.retry.addEventListener("click", () => {
  if (retryAction && !ui.retry.hidden) return run(retryAction);
});
ui.restart.addEventListener("click", () => {
  if (!busy && !ui.recovery.hidden) reset();
});
ui.replay.addEventListener("click", () => {
  if (!busy && !ui.result.hidden) reset();
});
controls();
