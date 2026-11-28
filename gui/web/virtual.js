"use strict";
/* Virtualización ligera de listas largas (#lib-list, #q-list, #pick-list) sin dependencias externas.
   Mantiene el DOM en ~30-60 filas visibles aunque existan 10.000-25.000+ canciones. */
window.mountVirtualList = function mountVirtualList(opts) {
  const { scroller, container, renderRow, overscan = 12, threshold = 80 } = opts;
  let items = Array.isArray(opts.items) ? opts.items : [];
  let rowHeight = Math.max(36, Number(opts.rowHeight) || 62);
  let lastKey = "";
  let rafId = 0;
  let destroyed = false;
  let calibrated = false;

  container.style.overflowAnchor = "none";

  function clearPadding() {
    container.style.paddingTop = "";
    container.style.paddingBottom = "";
  }

  function calibrateHeight() {
    if (calibrated || !container.firstElementChild) return;
    const h = container.firstElementChild.offsetHeight;
    if (h >= 36 && h < 160) {
      const gap = parseFloat(getComputedStyle(container).rowGap) || 0;
      const measured = h + gap;
      calibrated = true;
      if (Math.abs(measured - rowHeight) >= 1) {
        rowHeight = measured;
        return true;
      }
    }
    return false;
  }

  function renderSlice(force = false) {
    if (destroyed) return;
    if (!items.length) {
      lastKey = "empty";
      clearPadding();
      container.innerHTML = "";
      return;
    }
    if (items.length <= threshold) {
      if (!force && lastKey === "full:" + items.length) return;
      lastKey = "full:" + items.length;
      clearPadding();
      container.innerHTML = items.map((item, i) => renderRow(item, i)).join("");
      return;
    }

    const scRect = scroller.getBoundingClientRect();
    const ctRect = container.getBoundingClientRect();
    const viewH = scroller.clientHeight || window.innerHeight || 720;
    const scrollOffset = scroller === container ? scroller.scrollTop : Math.max(0, scRect.top - ctRect.top);

    const visible = Math.ceil(viewH / rowHeight);
    const start = Math.max(0, Math.floor(scrollOffset / rowHeight) - overscan);
    const end = Math.min(items.length, Math.max(start + 1, start + visible + overscan * 2));
    const key = `${items.length}:${start}:${end}`;
    if (!force && key === lastKey) return;
    lastKey = key;

    container.style.paddingTop = (start * rowHeight) + "px";
    container.style.paddingBottom = (Math.max(0, items.length - end) * rowHeight) + "px";

    let html = "";
    for (let i = start; i < end; i++) {
      html += renderRow(items[i], i);
    }
    container.innerHTML = html;

    if (calibrateHeight()) {
      container.style.paddingTop = (start * rowHeight) + "px";
      container.style.paddingBottom = (Math.max(0, items.length - end) * rowHeight) + "px";
    }
  }

  function scheduleRender() {
    if (destroyed || rafId) return;
    rafId = requestAnimationFrame(() => {
      rafId = 0;
      renderSlice(false);
    });
  }

  function onScroll() { scheduleRender(); }
  function onResize() { lastKey = ""; calibrated = false; scheduleRender(); }

  scroller.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onResize, { passive: true });
  renderSlice(true);

  return {
    update(newItems) {
      items = Array.isArray(newItems) ? newItems : [];
      lastKey = "";
      renderSlice(true);
    },
    refresh() {
      lastKey = "";
      renderSlice(true);
    },
    scrollToIndex(idx) {
      if (idx < 0 || idx >= items.length) return;
      const targetTop = idx * rowHeight;
      if (scroller === container) {
        scroller.scrollTop = Math.max(0, targetTop - Math.floor((scroller.clientHeight || 400) / 2));
      } else {
        const offsetInScroller = (container.offsetTop || 0) + targetTop;
        scroller.scrollTop = Math.max(0, offsetInScroller - Math.floor((scroller.clientHeight || 400) / 2));
      }
      scheduleRender();
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      cancelAnimationFrame(rafId);
      scroller.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onResize);
      clearPadding();
    },
  };
};
