function learningPathStatusLabel(value) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : "All audiences";
}

function learningPathBookRow(book) {
  const metadata = book.book_metadata || {};
  const levels = (metadata.educational_levels || []).filter(function (value) {
    return value !== "level_unspecified";
  });
  const levelTags = levels.length
    ? levels.map(function (level) {
        return '<span class="tag gray">' + esc(learningPathStatusLabel(level)) + "</span>";
      }).join("")
    : '<span class="tag gray">Audience not specified</span>';
  return '<div class="path-book"><button class="table-link" data-detail="' +
    esc(book.publication_id) + '">' + esc(book.title) + '</button><div>' +
    esc((book.authors || []).slice(0, 2).join(", ") || "Author not listed") +
    " · " + esc(book.publication_year || "Year unavailable") +
    '</div><span class="path-level-tags">' + levelTags + "</span></div>";
}

function learningPathStep(step, index, count, result) {
  const books = (result && result.items) || [];
  const previousDisabled = index === 0 ? " disabled" : "";
  const nextDisabled = index === count - 1 ? " disabled" : "";
  const matches = '<span class="eyebrow">Stage ' + (index + 1) + " · " +
    fmt(result ? result.total : 0) + " matching textbooks</span>";
  const actions = '<div class="step-actions"><button class="icon-button" data-path-move="' +
    index + ':-1"' + previousDisabled + ' aria-label="Move topic earlier">↑</button>' +
    '<button class="icon-button" data-path-move="' + index + ':1"' + nextDisabled +
    ' aria-label="Move topic later">↓</button><button class="icon-button remove" data-path-remove="' +
    index + '" aria-label="Remove topic">×</button></div>';
  let content;
  if (books.length) {
    content = '<div class="path-books">' + books.map(learningPathBookRow).join("") + "</div>";
  } else {
    const audience = state.pathLevel
      ? 'No selected textbooks have a source-text audience tag for "' + esc(state.pathLevel) + '" in this topic yet.'
      : "No selected textbooks match this topic in the current catalog.";
    content = '<div class="path-empty">' + audience +
      ' Missing audience labels stay unset. <button class="text-link" data-page="discovery">Review discovery records →</button></div>';
  }
  return '<article class="learning-step"><div class="step-index">' +
    String(index + 1).padStart(2, "0") + '</div><div class="step-main"><div class="step-heading"><div>' +
    matches + "<h3>" + esc(step.label) + "</h3></div>" + actions +
    "</div>" + content + "</div></article>";
}

async function loadLearningPath() {
  const host = document.getElementById("learning-path-results");
  const details = document.getElementById("learning-path-details");
  if (!host || (details && !details.open)) return;
  if (!state.learningPath.length) {
    host.innerHTML = '<div class="path-empty">Add a topic to start a learning path.</div>';
    return;
  }
  host.innerHTML = '<div class="loading">Finding matching textbooks in the catalog…</div>';
  try {
    const results = await Promise.all(state.learningPath.map(async function (step) {
      const params = new URLSearchParams({
        page: "1",
        page_size: "4",
        sort: "score",
        order: "desc",
        resource_type: "textbook",
        selected_only: "true",
        topic: step.query
      });
      if (step.category) params.set("category", step.category);
      if (state.pathLevel) params.set("education_level", state.pathLevel);
      return api("/api/catalog/search?" + params.toString());
    }));
    const matchCount = results.reduce(function (sum, result) {
      return sum + Number(result.total || 0);
    }, 0);
    const audience = state.pathLevel
      ? "Audience: " + learningPathStatusLabel(state.pathLevel)
      : "All cataloged audiences";
    host.innerHTML = '<div class="path-summary"><span>' + fmt(state.learningPath.length) +
      " ordered topic stages</span><span>" + fmt(matchCount) +
      ' topic-to-textbook matches · results may overlap</span><span>' + esc(audience) +
      '</span></div><div class="learning-path-steps">' +
      state.learningPath.map(function (step, index) {
        return learningPathStep(step, index, state.learningPath.length, results[index]);
      }).join("") +
      '</div><p class="path-footnote">This editable sequence starts with the machine-learning example in your brief. Results are selected records from the catalog; the system does not infer prerequisites or fill missing audience labels.</p>';
    host.querySelectorAll("[data-detail]").forEach(function (button) {
      button.onclick = function () { showRecord(button.dataset.detail); };
    });
    host.querySelectorAll("[data-page]").forEach(function (button) {
      button.onclick = function () { go(button.dataset.page); };
    });
    host.querySelectorAll("[data-path-move]").forEach(function (button) {
      button.onclick = function () {
        const parts = button.dataset.pathMove.split(":").map(Number);
        const next = parts[0] + parts[1];
        if (next < 0 || next >= state.learningPath.length) return;
        [state.learningPath[parts[0]], state.learningPath[next]] =
          [state.learningPath[next], state.learningPath[parts[0]]];
        loadLearningPath();
      };
    });
    host.querySelectorAll("[data-path-remove]").forEach(function (button) {
      button.onclick = function () {
        state.learningPath.splice(Number(button.dataset.pathRemove), 1);
        loadLearningPath();
      };
    });
  } catch (error) {
    host.innerHTML = '<div class="path-empty">Learning-path records could not be loaded: ' +
      esc(error.message) + "</div>";
  }
}

function resetLearningPath() {
  state.learningPath = [
    {label: "Linear algebra", query: "linear algebra", category: "mathematics_optimization"},
    {label: "Probability theory", query: "probability theory", category: "mathematics_optimization"},
    {label: "Statistical learning", query: "statistical learning", category: "ai_ml"},
    {label: "Deep learning", query: "deep learning", category: "ai_ml"},
    {label: "Transformers", query: "transformers", category: "ai_ml"},
    {label: "Advanced model optimization", query: "model optimization", category: "ai_ml"}
  ];
  state.pathLevel = "";
  const level = document.getElementById("path-level");
  if (level) level.value = "";
  loadLearningPath();
}

function addConfiguredLearningPathTopic() {
  const input = document.getElementById("path-topic-add");
  const value = input ? input.value : "";
  if (!value) {
    toast("Choose a configured taxonomy topic first");
    return;
  }
  const parts = value.split("::");
  state.learningPath.push({label: parts.slice(1).join("::"), query: parts.slice(1).join("::"), category: parts[0]});
  input.value = "";
  loadLearningPath();
}

function addCustomLearningPathTopic() {
  const input = document.getElementById("path-custom-topic");
  const label = input ? input.value.trim() : "";
  if (!label) {
    toast("Enter a topic phrase first");
    return;
  }
  state.learningPath.push({label: label, query: label});
  input.value = "";
  loadLearningPath();
}

document.addEventListener("click", function (event) {
  const target = event.target.closest ? event.target : null;
  if (!target) return;
  const openButton = target.closest("[data-path-open]");
  if (openButton) {
    const details = document.getElementById("learning-path-details");
    if (details) {
      const wasOpen = details.open;
      details.open = true;
      details.scrollIntoView({behavior: "smooth", block: "start"});
      if (wasOpen) loadLearningPath();
    }
  }
  if (target.closest("#path-add-topic")) addConfiguredLearningPathTopic();
  if (target.closest("#path-add-custom")) addCustomLearningPathTopic();
  if (target.closest("#path-reset")) resetLearningPath();
});

document.addEventListener("change", function (event) {
  if (event.target && event.target.id === "path-level") {
    state.pathLevel = event.target.value;
    loadLearningPath();
  }
});

document.addEventListener("toggle", function (event) {
  if (event.target && event.target.id === "learning-path-details" && event.target.open) {
    loadLearningPath();
  }
}, true);
