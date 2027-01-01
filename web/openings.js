(() => {
  const bar = document.getElementById('openings');
  const teams = Array.from(document.querySelectorAll('.team'));
  const filters = Array.from(bar.querySelectorAll('[data-team]'));
  const count = document.querySelector('#role-count');
  const names = new Set(teams.map(t => t.id));
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  function update() {
    const hash = location.hash.slice(1);
    const selected = names.has(hash) ? hash : 'all';
    for (const f of filters) {
      if (f.dataset.team === selected) f.setAttribute('aria-current', 'true');
      else f.removeAttribute('aria-current');
    }
    for (const team of teams) team.hidden = selected !== 'all' && selected !== team.id;
    const n = document.querySelectorAll('.team:not([hidden]) .role').length;
    count.textContent = n + ' openings shown';
  }
  function show() {
    bar.scrollIntoView({block:'start',behavior:reduced.matches?'instant':'smooth'});
  }
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.shiftKey || event.metaKey) return;
    const link=event.target.closest('a[href^="#"]');
    if (!link || (link.hash !== '#openings' && !names.has(link.hash.slice(1)))) return;
    event.preventDefault();
    if (link.hash !== location.hash) history.pushState(null, '', link.hash);
    update();
    const active = bar.querySelector('[aria-current]');
    active.focus({preventScroll:true});
    show();
  });
  addEventListener('popstate', update);
  addEventListener('hashchange', update);
  update();
  if (names.has(location.hash.slice(1))) addEventListener('load', () => bar.scrollIntoView({block:'start',behavior:'instant'}), {once:true});
})();

(() => {
  const album = document.querySelector('#album');
  const pages = album.querySelector('.pages');
  const cards = Array.from(pages.children);
  const count = album.querySelector('.count');
  const playback = album.querySelector('.rotate');
  const output = album.querySelector('.announcement');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const interval = 4350;
  let index = 0, timer, gesture;
  let visible = false, hovering = false, paused = reduced.matches;

  function schedule() {
    clearTimeout(timer);
    if (visible && !document.hidden && !paused && !hovering && !gesture) {
      timer = setTimeout(() => turn(1, false), interval);
    }
  }
  function setPaused(value) {
    paused = value;
    playback.title = paused ? 'Play photos' : 'Pause photos';
    playback.setAttribute('aria-label', playback.title);
    playback.classList.toggle('stopped', paused);
    schedule();
  }
  function turn(direction, manual = true) {
    const length = cards.length, half = Math.floor(length / 2);
    index = (index + direction + length) % length;
    cards.forEach((card, i) => {
      card.dataset.at = (i - index + length + half) % length - half;
      card.setAttribute('aria-hidden', String(i !== index));
    });
    count.textContent = (index + 1) + ' / ' + length;
    if (manual) {
      const image = cards[index].firstElementChild;
      output.textContent = 'Photo ' + (index + 1) + ' of ' + length + '. ' +
        (image.alt || image.getAttribute('aria-label'));
      setPaused(true);
    } else {
      schedule();
    }
  }

  album.querySelector('.prev').addEventListener('click', () => turn(-1));
  album.querySelector('.next').addEventListener('click', () => turn(1));
  playback.addEventListener('click', () => setPaused(!paused));
  album.addEventListener('keydown', event => {
    if (event.metaKey || event.altKey || event.ctrlKey) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      turn(event.key === 'ArrowLeft' ? -1 : 1);
    }
  });
  album.addEventListener('focusin', event => {
    if (event.target.matches(':focus-visible') && !album.contains(event.relatedTarget)) setPaused(true);
  });
  pages.addEventListener('pointerenter', event => {
    if (event.pointerType === 'mouse') { hovering = true; schedule(); }
  });
  pages.addEventListener('pointerleave', () => { hovering = false; schedule(); });
  pages.addEventListener('dragstart', event => event.preventDefault());
  pages.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    gesture = {x:event.clientX, y:event.clientY, id:event.pointerId};
    pages.setPointerCapture(event.pointerId);
    schedule();
  });
  pages.addEventListener('pointerup', event => {
    if (!gesture || event.pointerId !== gesture.id) return;
    const x = event.clientX - gesture.x, y = event.clientY - gesture.y;
    gesture = null;
    if (Math.abs(x) > 35 && Math.abs(x) > Math.abs(y) * 1.4) {
      turn(x < 0 ? 1 : -1);
    } else if (Math.abs(x) < 8 && Math.abs(y) < 8) {
      const bounds = pages.getBoundingClientRect();
      turn(event.clientX < bounds.left + bounds.width / 2 ? -1 : 1);
    } else {
      schedule();
    }
  });
  pages.addEventListener('pointercancel', () => { gesture = null; schedule(); });
  reduced.addEventListener('change', () => { if (reduced.matches) setPaused(true); });
  document.addEventListener('visibilitychange', schedule);
  setPaused(paused);
  new IntersectionObserver(([entry]) => {
    visible = entry.intersectionRatio >= 0.4;
    schedule();
  }, {threshold:[0, 0.4]}).observe(album);
})();
