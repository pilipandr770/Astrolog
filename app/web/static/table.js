/* Der Tisch: Neigen, Mischen, Auslegen. Ohne JavaScript funktionieren alle
   Formulare trotzdem; die Karten mischt immer der Server, hier wird nur gezeigt. */
(() => {
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Der Tisch folgt dem Zeiger ein wenig
  document.querySelectorAll("[data-tilt]").forEach((scene) => {
    const target = scene.firstElementChild;
    if (still || !target || target.matches("[data-deck]")) return;
    scene.addEventListener("pointermove", (event) => {
      const box = scene.getBoundingClientRect();
      const x = (event.clientX - box.left) / box.width - 0.5;
      const y = (event.clientY - box.top) / box.height - 0.5;
      target.style.setProperty("--tilt-y", `${(x * 10).toFixed(2)}deg`);
      target.style.setProperty("--tilt-x", `${(y * -8).toFixed(2)}deg`);
    });
    scene.addEventListener("pointerleave", () => {
      target.style.removeProperty("--tilt-x");
      target.style.removeProperty("--tilt-y");
    });
  });

  // Karussell der Startseite: wischen, Reiter antippen oder dem gelben Strich zusehen
  const carousel = document.querySelector("[data-carousel]");
  if (carousel) {
    const track = carousel.querySelector("[data-track]");
    const slides = [...carousel.querySelectorAll("[data-slide]")];
    const tabs = [...carousel.querySelectorAll("[data-go]")];
    const pause = carousel.querySelector("[data-pause]");
    let current = 0;

    const mark = (index) => {
      current = index;
      slides.forEach((slide, i) => {
        slide.classList.toggle("active", i === index);
        slide.inert = i !== index;
      });
      tabs.forEach((tab, i) => tab.toggleAttribute("aria-current", i === index));
    };
    const show = (index) => {
      mark(index);
      track.scrollTo({ left: slides[index].offsetLeft, behavior: still ? "auto" : "smooth" });
    };
    const automatic = (on) => {
      carousel.classList.toggle("auto", on);
      pause.classList.toggle("stopped", !on);
      pause.setAttribute("aria-label", on ? pause.dataset.pauseLabel : pause.dataset.playLabel);
    };

    carousel.classList.add("ready");
    mark(0);
    // Gewischt oder gescrollt: die Reiter folgen, sobald das Blatt ruht
    let settle;
    track.addEventListener("scroll", () => {
      clearTimeout(settle);
      settle = setTimeout(() => {
        const index = Math.round(track.scrollLeft / track.clientWidth);
        if (index !== current && slides[index]) mark(index);
      }, 120);
    }, { passive: true });
    // Wer selbst wählt, bleibt dort
    tabs.forEach((tab, i) => tab.addEventListener("click", (event) => {
      event.preventDefault();
      automatic(false);
      show(i);
    }));
    ["touchstart", "wheel"].forEach((name) => track.addEventListener(name, () => automatic(false), { passive: true }));

    if (!still) {
      pause.hidden = false;
      automatic(true);
      pause.addEventListener("click", () => automatic(!carousel.classList.contains("auto")));
      carousel.addEventListener("animationend", (event) => {
        if (event.animationName === "fill") show((current + 1) % slides.length);
      });
      // Anhalten, solange jemand liest oder mit der Tastatur darin ist
      const hold = (on) => carousel.classList.toggle("holding", on);
      track.addEventListener("pointerenter", (event) => { if (event.pointerType === "mouse") hold(true); });
      track.addEventListener("pointerleave", () => hold(false));
      track.addEventListener("focusin", () => hold(true));
      track.addEventListener("focusout", () => hold(false));
    }
  }

  // Riffeln: zwei Hälften auseinander, dann abwechselnd zurück
  function riffle() {
    if (still) return Promise.resolve();
    // Auf kleinen Bildschirmen steht der Knopf unter dem Stapel
    document.querySelector("[data-deck]").scrollIntoView({ behavior: "smooth", block: "center" });
    const leaves = [...document.querySelectorAll("[data-deck] .leaf")];
    const runs = leaves.map((leaf, i) => {
      const side = i % 2 ? 1 : -1;
      const rest = getComputedStyle(leaf).transform;
      const out = `translate3d(${side * 70}px, ${-i * 0.7}px, ${i + 20}px) rotateZ(${side * 9}deg) rotateY(${side * -16}deg)`;
      const up = `translate3d(${side * 14}px, ${-18 - i}px, ${i * 3}px) rotateZ(${side * -3}deg)`;
      return leaf.animate(
        [{ transform: rest }, { transform: out, offset: 0.3 }, { transform: up, offset: 0.65 }, { transform: rest }],
        { duration: 950, delay: i * 14, easing: "cubic-bezier(.4, 0, .2, 1)", iterations: 1 },
      ).finished;
    });
    return Promise.all(runs);
  }

  const form = document.querySelector("[data-ask]");
  if (form) {
    const message = form.querySelector("[data-message]");
    const shuffle = form.querySelector("[data-shuffle]");
    const draw = form.querySelector("[data-draw]");
    form.addEventListener("submit", async (event) => {
      if (event.submitter === draw) return;
      event.preventDefault();
      shuffle.disabled = draw.disabled = true;
      message.textContent = "";
      try {
        const [response] = await Promise.all([
          fetch(form.action, { method: "POST", body: new FormData(form), headers: { Accept: "application/json" } }),
          riffle(),
        ]);
        const data = await response.json();
        if (response.ok) {
          form.elements.r.value = data.reading;
          message.textContent = data.note;
          shuffle.classList.add("quiet");
          draw.classList.remove("quiet");
        } else {
          message.textContent = data.error;
        }
      } catch {
        form.submit();
        return;
      }
      shuffle.disabled = false;
      draw.disabled = !form.elements.r.value;
    });
  }

  // Auslegen: jede Karte fliegt verdeckt von unten an ihren Platz und dreht sich um
  const cross = document.querySelector("[data-deal]");
  if (cross && !still) {
    const home = cross.getBoundingClientRect();
    cross.scrollIntoView({ block: "center" });
    cross.querySelectorAll(".slot").forEach((slot, i) => {
      const dx = home.width * 0.4 - slot.offsetLeft;
      const dy = home.height * 0.9 - slot.offsetTop;
      const delay = i * 230;
      slot.animate(
        [{ translate: `${dx}px ${dy}px`, opacity: 0 }, { opacity: 1, offset: 0.2 }, { translate: "0 0", opacity: 1 }],
        { duration: 620, delay, easing: "cubic-bezier(.2, .8, .25, 1)", fill: "backwards" },
      );
      slot.querySelector(".flip").animate(
        [{ transform: "rotateY(180deg)" }, { transform: "rotateY(180deg)", offset: 0.45 }, { transform: "rotateY(0deg) translateZ(40px)", offset: 0.82 }, { transform: "rotateY(0deg)" }],
        { duration: 1150, delay, easing: "ease-in-out", fill: "backwards" },
      );
    });
    history.replaceState(null, "", location.pathname);
  }

  // Eine Antwort dauert einige Sekunden: nicht zweimal senden
  document.querySelectorAll("form[data-busy]").forEach((busy) => {
    busy.addEventListener("submit", () => {
      busy.querySelector("button").disabled = true;
      busy.querySelector("[data-busy-note]").hidden = false;
    });
  });

  const teaser = document.querySelector("[data-teaser-url]");
  if (teaser) {
    fetch(teaser.dataset.teaserUrl, { method: "POST", headers: { "X-CSRF-Token": teaser.dataset.csrf, Accept: "application/json" } })
      .then((response) => response.json())
      .then((data) => { teaser.textContent = data.text || data.error || teaser.dataset.failed; })
      .catch(() => { teaser.textContent = teaser.dataset.failed; });
  }

  // Nach der Zahlung: nachsehen, bis sich der Stand ändert
  const waiting = document.querySelector("[data-status-url]");
  if (waiting) {
    const timer = setInterval(async () => {
      try {
        const response = await fetch(waiting.dataset.statusUrl, { headers: { Accept: "application/json" } });
        const data = await response.json();
        if (data.status !== waiting.dataset.status) {
          clearInterval(timer);
          location.reload();
        }
      } catch { /* nächster Versuch */ }
    }, 4000);
  }
})();
