/* INFOBoard - zachowanie panelu: okna dialogowe, menu akcji, nawigacja mobilna, komunikaty.
 *
 * Okna dialogowe to natywne <dialog class="ui-modal">. Przycisk z data-modal-open="#id"
 * otwiera okno; przed otwarciem na oknie wywolywane jest zdarzenie "modal:show", ktorego
 * event.relatedTarget to przycisk (z niego strony czytaja data-* i wypelniaja formularz).
 */
(function () {
  "use strict";

  function closeMenus(except) {
    document.querySelectorAll("details.ib-menu[open]").forEach(function (m) {
      if (m !== except) m.removeAttribute("open");
    });
  }

  function openModal(dialog, trigger) {
    var ev = new Event("modal:show");
    Object.defineProperty(ev, "relatedTarget", { value: trigger });
    dialog.dispatchEvent(ev);
    closeMenus();
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    var first = dialog.querySelector("[autofocus], input:not([type=hidden]):not([readonly]), select, textarea");
    if (first) first.focus();
  }

  document.addEventListener("click", function (e) {
    var opener = e.target.closest("[data-modal-open]");
    if (opener) {
      var dialog = document.querySelector(opener.getAttribute("data-modal-open"));
      if (dialog) {
        e.preventDefault();
        openModal(dialog, opener);
      }
      return;
    }

    var closer = e.target.closest("[data-modal-close]");
    if (closer) {
      var d = closer.closest("dialog");
      if (d) d.close();
      return;
    }

    // klik w tlo okna (poza jego trescia) zamyka okno
    if (e.target.tagName === "DIALOG" && e.target.classList.contains("ui-modal")) {
      var r = e.target.getBoundingClientRect();
      var inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
      if (!inside) e.target.close();
      return;
    }

    var dismiss = e.target.closest("[data-dismiss]");
    if (dismiss) {
      var box = dismiss.closest(dismiss.getAttribute("data-dismiss"));
      if (box) box.remove();
      return;
    }

    var navToggle = e.target.closest("[data-nav-toggle]");
    if (navToggle) {
      setNav(document.querySelector(".ib-shell").getAttribute("data-nav-open") !== "true");
      return;
    }

    // klik poza otwartym menu zamyka je; klik w pozycje menu tez
    var menu = e.target.closest("details.ib-menu");
    closeMenus(menu);
    if (menu && e.target.closest(".ib-menu__item")) menu.removeAttribute("open");
  });

  document.addEventListener("toggle", function (e) {
    if (e.target.matches && e.target.matches("details.ib-menu") && e.target.open) closeMenus(e.target);
  }, true);

  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    var open = document.querySelector("details.ib-menu[open]");
    if (open) {
      open.removeAttribute("open");
      open.querySelector("summary").focus();
    }
    setNav(false);
  });

  function setNav(open) {
    var shell = document.querySelector(".ib-shell");
    if (!shell) return;
    shell.setAttribute("data-nav-open", open ? "true" : "false");
    var scrim = document.querySelector(".ib-scrim");
    if (scrim) scrim.hidden = !open;
    document.querySelectorAll("[data-nav-toggle]").forEach(function (b) {
      b.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  // komunikaty o sukcesie znikaja same, bledy zostaja do zamkniecia
  document.querySelectorAll(".ib-messages [data-autohide]").forEach(function (el) {
    setTimeout(function () { el.remove(); }, 6000);
  });

  /**
   * Filtrowanie kart po nazwie (pole wyszukiwania na listach tablic).
   * Karta musi miec data-search="...", a jej tytul element [data-search-title].
   */
  window.ibAttachSearch = function (inputId, clearId, gridId, emptyText) {
    var input = document.getElementById(inputId);
    var clear = document.getElementById(clearId);
    var grid = document.getElementById(gridId);
    if (!input || !grid) return;
    var cards = Array.prototype.slice.call(grid.querySelectorAll("[data-search]"));
    var empty = null;
    var timer = null;

    function norm(s) {
      return (s || "").toString().toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").trim();
    }

    function highlight(card, raw) {
      var el = card.querySelector("[data-search-title]");
      if (!el) return;
      var original = el.getAttribute("data-original");
      if (original === null) {
        original = el.textContent.trim();
        el.setAttribute("data-original", original);
      }
      el.textContent = "";
      var idx = raw ? norm(original).indexOf(norm(raw)) : -1;
      if (idx < 0) { el.textContent = original; return; }
      var end = idx + norm(raw).length;
      var mark = document.createElement("mark");
      mark.textContent = original.slice(idx, end);
      el.append(original.slice(0, idx), mark, original.slice(end));
    }

    function apply() {
      var q = norm(input.value);
      var visible = 0;
      cards.forEach(function (card) {
        var match = !q || norm(card.getAttribute("data-search")).indexOf(q) !== -1;
        card.hidden = !match;
        highlight(card, match ? input.value.trim() : "");
        if (match) visible++;
      });
      if (clear) clear.hidden = !input.value;
      if (!visible && cards.length) {
        if (!empty) {
          empty = document.createElement("div");
          empty.className = "ib-noresults ui-card ui-empty";
          var t = document.createElement("p");
          t.className = "ui-empty__title";
          t.textContent = emptyText || "Brak wyników";
          var s = document.createElement("p");
          s.className = "ui-empty__text";
          s.textContent = "Sprawdź pisownię albo wyczyść wyszukiwanie.";
          empty.append(t, s);
        }
        grid.appendChild(empty);
      } else if (empty && empty.parentNode) {
        empty.remove();
      }
    }

    input.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(apply, 120);
    });
    if (clear) {
      clear.hidden = true;
      clear.addEventListener("click", function () {
        input.value = "";
        input.focus();
        apply();
      });
    }
    var preset = new URLSearchParams(location.search).get("q");
    if (preset) { input.value = preset; apply(); }
  };
})();
