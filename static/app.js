// static/app.js
let gameId = null;

const el = (id) => document.getElementById(id);
const searchBtn = el("search-btn");
const mangaNameInput = el("manga-name");
const searchResults = el("search-results");
const setupDiv = el("setup");
const gameDiv = el("game");
const imageEl = el("manga-image");
const scoreEl = el("score");
const feedbackEl = el("feedback");
const guessInput = el("guess-input");
const checkBtn = el("check-btn");
const nextBtn = el("next-btn");
const gameStatus = el("game-status");

searchBtn.addEventListener("click", async () => {
  const name = mangaNameInput.value.trim();
  if (!name) return alert("Type a manga name first.");
  searchResults.innerHTML = "Searching...";
  const res = await fetch(`/api/search?name=${encodeURIComponent(name)}`);
  const data = await res.json();
  searchResults.innerHTML = "";
  if (!data || data.length === 0) {
    searchResults.innerText = "No results.";
    return;
  }
  data.forEach(h => {
    const b = document.createElement("button");
    b.className = "result-btn";
    b.textContent = h.title;
    b.onclick = () => startGame(h);
    searchResults.appendChild(b);
  });
});

async function startGame(hit) {
  // start backend game
  searchResults.innerHTML = "Starting...";
  const res = await fetch("/api/start", {
    method: "POST",
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({manga_id: hit.id, manga_name: hit.title})
  });
  const data = await res.json();
  if (data.error) return alert("Error: " + data.error);
  gameId = data.game_id;
  setupDiv.classList.add("hidden");
  gameDiv.classList.remove("hidden");
  scoreEl.textContent = "Score: 0";
  feedbackEl.textContent = "";
  if (data.has_image) {
    imageEl.src = data.image_url;
    gameStatus.textContent = "";
  } else {
    imageEl.src = "";
    gameStatus.textContent = "Preparing images, please wait...";
  }
}

checkBtn.addEventListener("click", async () => {
  if (!gameId) return;
  const guess = guessInput.value.trim();
  if (!guess) return alert("Type a chapter number.");
  checkBtn.disabled = true;
  const res = await fetch("/api/guess", {
    method: "POST",
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({game_id: gameId, guess})
  });
  const data = await res.json();
  if (data.error) {
    feedbackEl.textContent = "Error: " + data.error;
    checkBtn.disabled = false;
    return;
  }
  feedbackEl.textContent = `Actual: ${data.actual} — Points: +${data.points} — Total: ${data.total_score}`;
  scoreEl.textContent = `Score: ${data.total_score}`;
  nextBtn.disabled = false;
});

nextBtn.addEventListener("click", async () => {
  nextBtn.disabled = true;
  feedbackEl.textContent = "";
  const res = await fetch(`/api/next?game_id=${gameId}`);
  if (res.status === 202) {
    // server is still loading buffer
    gameStatus.textContent = "Loading next image, please wait...";
    // poll until ready
    setTimeout(async () => {
      const r2 = await fetch(`/api/next?game_id=${gameId}`);
      const d2 = await r2.json();
      if (d2.image_url) {
        imageEl.src = d2.image_url;
        gameStatus.textContent = "";
      } else {
        gameStatus.textContent = "Still loading...";
      }
    }, 1200);
    return;
  }
  const data = await res.json();
  if (data.error) {
    feedbackEl.textContent = "Error: " + data.error;
    return;
  }
  if (data.has_image) {
    imageEl.src = data.image_url;
    guessInput.value = "";
    checkBtn.disabled = false;
    nextBtn.disabled = true;
    gameStatus.textContent = "";
  } else {
    gameStatus.textContent = "No image yet.";
  }
});
