const socket = io({ transports: ["polling"] });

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
