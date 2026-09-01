const socket = io({ transports: ["polling"] });

const gameRoom = document.querySelector(".game-room");
const roomId = gameRoom.dataset.room;
const myColor = gameRoom.dataset.color; // "white" | "black" | "spectator"

const game = new Chess(); // local copy for move legality / UX only — server is authoritative
let myTurn = false;

const turnIndicator = document.getElementById("turnIndicator");
const overlay = document.getElementById("gameOverOverlay");
const overlayTitle = document.getElementById("gameOverTitle");
const overlayDetail = document.getElementById("gameOverDetail");
const topClockEl = document.getElementById("topPlayerClock");
const bottomClockEl = document.getElementById("bottomPlayerClock");

// myColor determines which physical row (top/bottom) is white vs black
const topIsWhite = myColor === "black"; // if I'm black, White sits on top
let clockTicker = null;

function formatClock(seconds) {
  seconds = Math.max(0, Math.round(seconds));
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m + ":" + String(s).padStart(2, "0");
}

function renderClocks(whiteSeconds, blackSeconds, activeColor, clockActive) {
  const topEl = topClockEl;
  const bottomEl = bottomClockEl;
  const topSeconds = topIsWhite ? whiteSeconds : blackSeconds;
  const bottomSeconds = topIsWhite ? blackSeconds : whiteSeconds;

  [topEl, bottomEl].forEach((el) => {
    if (el) el.style.display = "inline-block";
  });
  if (topEl) topEl.textContent = formatClock(topSeconds);
  if (bottomEl) bottomEl.textContent = formatClock(bottomSeconds);

  [[topEl, topIsWhite], [bottomEl, !topIsWhite]].forEach(([el, isWhiteRow]) => {
    if (!el) return;
    const secs = isWhiteRow ? whiteSeconds : blackSeconds;
    el.classList.toggle("is-low", secs <= 30);
    el.classList.toggle("is-ticking", clockActive && isWhiteRow === (activeColor === "white"));
  });
}

function startClockTicker(whiteSeconds, blackSeconds, activeColor, clockActive) {
  if (clockTicker) clearInterval(clockTicker);
  let w = whiteSeconds;
  let b = blackSeconds;
  renderClocks(w, b, activeColor, clockActive);
  if (!clockActive) return;
  clockTicker = setInterval(() => {
    if (activeColor === "white") w = Math.max(0, w - 1);
    else b = Math.max(0, b - 1);
    renderClocks(w, b, activeColor, clockActive);
  }, 1000);
}

function onDragStart(source, piece) {
  if (myColor === "spectator") return false;
  if (game.game_over()) return false;
  const pieceColor = piece[0] === "w" ? "white" : "black";
  if (pieceColor !== myColor) return false;
  if (!myTurn) return false;
  return true;
}

function onDrop(source, target) {
  const move = game.move({ from: source, to: target, promotion: "q" });
  if (move === null) return "snapback";

  let uci = source + target;
  if (move.flags.indexOf("p") !== -1) uci += "q"; // auto-queen promotion

  socket.emit("move", { room: roomId, uci: uci });
  myTurn = false;
  updateTurnIndicator();
}

function onSnapEnd() {
  board.position(game.fen());
}

const board = Chessboard("board", {
  draggable: true,
  position: "start",
  orientation: myColor === "black" ? "black" : "white",
  onDragStart: onDragStart,
  onDrop: onDrop,
  onSnapEnd: onSnapEnd,
  pieceTheme: "/static/vendor/chessboard/img/chesspieces/wikipedia/{piece}.png",
});

function updateTurnIndicator() {
  const turn = game.turn() === "w" ? "White" : "Black";
  turnIndicator.textContent = turn + " to move";
}

socket.on("connect", () => {
  socket.emit("join_game", { room: roomId });
});

socket.on("state_update", (data) => {
  game.load(data.fen);
  board.position(data.fen);
  myTurn = data.turn === myColor;
  turnIndicator.textContent = (data.turn === "white" ? "White" : "Black") + " to move" + (data.is_check ? " — check" : "");
  if (typeof data.white_clock === "number") {
    startClockTicker(data.white_clock, data.black_clock, data.turn, data.clock_active);
  }
});

socket.on("move_rejected", (data) => {
  board.position(game.fen());
});

socket.on("game_over", (data) => {
  if (clockTicker) clearInterval(clockTicker);
  let title, detail;
  const youWon =
    (data.result === "white" && myColor === "white") ||
    (data.result === "black" && myColor === "black");
  const youLost =
    (data.result === "white" && myColor === "black") ||
    (data.result === "black" && myColor === "white");

  if (data.result === "draw") {
    title = "Draw";
  } else if (youWon) {
    title = "You won";
  } else if (youLost) {
    title = "You lost";
  } else {
    title = data.result === "white" ? "White wins" : "Black wins";
  }

  const reasonText = {
    checkmate: "by checkmate",
    resignation: "by resignation",
    agreement: "by agreement",
    timeout: "on time",
  }[data.reason] || "";

  let ratingLine = "";
  if (!data.tournament) {
    if (myColor === "white") {
      const d = data.white_delta;
      ratingLine = `Your rating: ${data.white_new} (${d >= 0 ? "+" : ""}${d})`;
    } else if (myColor === "black") {
      const d = data.black_delta;
      ratingLine = `Your rating: ${data.black_new} (${d >= 0 ? "+" : ""}${d})`;
    }
  }

  overlayTitle.textContent = title;
  overlayDetail.textContent = [reasonText, ratingLine].filter(Boolean).join(" · ");
  overlay.style.display = "flex";
});

document.getElementById("resignBtn").addEventListener("click", () => {
  if (confirm("Resign this game?")) {
    socket.emit("resign", { room: roomId });
  }
});

document.getElementById("offerDrawBtn").addEventListener("click", () => {
  socket.emit("offer_draw", { room: roomId });
  alert("Draw offer sent.");
});

socket.on("draw_offered", () => {
  if (confirm("Your opponent offered a draw. Accept?")) {
    socket.emit("accept_draw", { room: roomId });
  }
});

updateTurnIndicator();
myTurn = myColor === "white";
