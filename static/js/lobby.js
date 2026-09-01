// Single socket shared by individual + team matchmaking.
// Polling transport matches the rest of the app; reconnection is handled
// explicitly so a dropped connection resyncs instead of showing a dead lobby.
const socket = io({
  transports: ["polling"],
  reconnection: true,
  reconnectionAttempts: Infinity,
  reconnectionDelay: 800,
  reconnectionDelayMax: 4000,
});

/* ------------------------------------------------------------------ */
/* Connection banner                                                   */
/* ------------------------------------------------------------------ */
const connBanner = document.getElementById("connBanner");

function showBanner(text) {
  if (!connBanner) return;
  connBanner.textContent = text;
  connBanner.hidden = false;
}
function hideBanner() {
  if (!connBanner) return;
  connBanner.hidden = true;
}

socket.on("connect", () => {
  hideBanner();
  // On (re)connect, ask the server for the authoritative team state so the
  // UI reflects reality even if we missed events while offline.
  socket.emit("team_state");
});
socket.io.on("reconnect_attempt", () => showBanner("Reconnecting…"));
socket.on("disconnect", () => showBanner("Connection lost — reconnecting…"));
socket.io.on("reconnect", () => showBanner("Reconnected"));

/* ------------------------------------------------------------------ */
/* Individual matchmaking                                              */
/* ------------------------------------------------------------------ */
const findBtn = document.getElementById("findMatchBtn");
const cancelBtn = document.getElementById("cancelBtn");
const clockLabel = document.getElementById("clockLabel");

let searching = false;

findBtn.addEventListener("click", () => {
  if (searching) return;
  searching = true;
  findBtn.classList.add("is-searching");
  clockLabel.textContent = "Searching…";
  cancelBtn.style.display = "inline-block";
  socket.emit("find_match");
});

cancelBtn.addEventListener("click", () => {
  socket.emit("cancel_search");
  resetButton();
});

function resetButton() {
  searching = false;
  findBtn.classList.remove("is-searching");
  clockLabel.textContent = "Find a match";
  cancelBtn.style.display = "none";
}

socket.on("searching", () => {
  clockLabel.textContent = "Searching…";
});

socket.on("search_cancelled", () => {
  resetButton();
});

socket.on("match_found", (data) => {
  window.location.href = "/game/" + data.room;
});

/* ------------------------------------------------------------------ */
/* Team matchmaking                                                    */
/* ------------------------------------------------------------------ */
const teamCard = document.getElementById("teamCard");
const teamTitle = document.getElementById("teamTitle");
const teamEmpty = document.getElementById("teamEmpty");
const teamBody = document.getElementById("teamBody");
const teamRoster = document.getElementById("teamRoster");
const teamFindBtn = document.getElementById("teamFindBtn");
const teamCancelBtn = document.getElementById("teamCancelBtn");
const teamStatus = document.getElementById("teamStatus");
const matchFound = document.getElementById("matchFound");
const matchBadge = document.getElementById("matchBadge");
const matchMyTeam = document.getElementById("matchMyTeam");
const matchOpponent = document.getElementById("matchOpponent");
const teamHistoryWrap = document.getElementById("teamHistoryWrap");
const teamHistory = document.getElementById("teamHistory");

let teamSearching = false;

function esc(s) {
  const d = document.createElement("div");
  d.textContent = s == null ? "" : String(s);
  return d.innerHTML;
}

teamFindBtn.addEventListener("click", () => {
  if (teamSearching) return;
  teamSearching = true;
  setTeamSearchingUI(true);
  socket.emit("team_find_match");
});

teamCancelBtn.addEventListener("click", () => {
  socket.emit("team_cancel_search");
});

function setTeamSearchingUI(on) {
  if (on) {
    teamFindBtn.textContent = "Searching…";
    teamFindBtn.disabled = true;
    teamFindBtn.classList.add("is-searching");
    teamCancelBtn.style.display = "inline-block";
    teamStatus.textContent = "Looking for an opposing team…";
  } else {
    teamFindBtn.textContent = "Find Match";
    teamFindBtn.disabled = false;
    teamFindBtn.classList.remove("is-searching");
    teamCancelBtn.style.display = "none";
  }
}

// Full authoritative state from the server (sent on connect + on changes).
socket.on("team_state", (state) => {
  renderTeamState(state);
});

socket.on("team_searching", () => {
  teamSearching = true;
  setTeamSearchingUI(true);
});

socket.on("team_search_cancelled", () => {
  teamSearching = false;
  setTeamSearchingUI(false);
  teamStatus.textContent = "";
});

socket.on("team_match_found", (data) => {
  teamSearching = false;
  setTeamSearchingUI(false);
  teamStatus.textContent = "";
  matchFound.hidden = false;
  matchBadge.textContent = "Match found";
  matchMyTeam.textContent = "Team " + (data.my_team || "");
  matchOpponent.textContent = "Team " + (data.opponent_team || "");
  if (data.board_room) {
    // Player has an assigned board — send them to their game.
    setTimeout(() => {
      window.location.href = "/game/" + data.board_room;
    }, 1200);
  } else {
    teamStatus.textContent =
      "Your team is matched. Waiting for your board assignment…";
  }
});

function renderTeamState(state) {
  if (!state || !state.team) {
    teamTitle.textContent = "No team assigned";
    teamEmpty.hidden = false;
    teamBody.hidden = true;
    teamHistoryWrap.hidden = true;
    return;
  }

  teamEmpty.hidden = true;
  teamBody.hidden = false;
  teamTitle.textContent = "Team " + state.team;

  // Roster
  teamRoster.innerHTML = "";
  (state.members || []).forEach((m) => {
    const li = document.createElement("li");
    li.className = "team-member" + (m.online ? " is-online" : "");
    li.innerHTML =
      '<span class="dot" aria-hidden="true"></span>' +
      '<span class="member-name">' +
      esc(m.display_name) +
      "</span>" +
      '<span class="member-rating">' +
      esc(m.rating) +
      "</span>";
    teamRoster.appendChild(li);
  });

  // Search state
  teamSearching = !!state.searching;
  setTeamSearchingUI(teamSearching);

  // Active match
  if (state.active_match) {
    matchFound.hidden = false;
    matchBadge.textContent =
      state.active_match.status === "live" ? "Match in progress" : "Match found";
    matchMyTeam.textContent = "Team " + state.team;
    matchOpponent.textContent = "Team " + state.active_match.opponent_team;
    if (state.active_match.board_room) {
      teamStatus.textContent = "You have a board — ";
      const a = document.createElement("a");
      a.href = "/game/" + state.active_match.board_room;
      a.textContent = "go to your game";
      a.className = "team-link";
      teamStatus.appendChild(a);
    } else {
      teamStatus.textContent =
        "Matched vs Team " +
        state.active_match.opponent_team +
        " — waiting for board assignment.";
    }
  } else {
    matchFound.hidden = true;
  }

  // History
  const hist = state.history || [];
  if (hist.length) {
    teamHistoryWrap.hidden = false;
    teamHistory.innerHTML = "";
    hist.forEach((h) => {
      const row = document.createElement("div");
      row.className = "wall-row";
      const result =
        h.result === "win"
          ? '<span class="pill pill-win">Won</span>'
          : h.result === "loss"
          ? '<span class="pill pill-loss">Lost</span>'
          : h.result === "draw"
          ? '<span class="pill pill-draw">Drew</span>'
          : '<span class="pill">' + esc(h.result) + "</span>";
      row.innerHTML =
        '<span class="wall-team">vs Team ' +
        esc(h.opponent_team) +
        "</span>" +
        '<span class="wall-score">' +
        esc(h.score) +
        "</span>" +
        result;
      teamHistory.appendChild(row);
    });
  } else {
    teamHistoryWrap.hidden = true;
  }
}
