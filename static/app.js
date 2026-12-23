'use strict';

const ROWS_ON_A_PAGE = 50;
const POLL_WHILE_WORKING = 1000;
const POLL_WHILE_IDLE = 15000;
const COPIED_SHOWN_FOR = 1500;

const byId = id => document.getElementById(id);

function setUpList() {
  const table = byId('list');
  if (!table) return;
  const body = table.tBodies[0];
  const search = byId('search');
  const onlyDifferent = byId('only-different');
  let page = 0;

  function show() {
    const words = search.value.trim().toLowerCase();
    const rows = [...body.rows];
    const wanted = rows.filter(row => row.dataset.search.includes(words) && !(onlyDifferent?.checked && 'same' in row.dataset));
    const pageCount = Math.ceil(wanted.length / ROWS_ON_A_PAGE);
    page = Math.max(0, Math.min(page, pageCount - 1));
    const visible = new Set(wanted.slice(page * ROWS_ON_A_PAGE, (page + 1) * ROWS_ON_A_PAGE));
    rows.forEach(row => { row.hidden = !visible.has(row); });
    byId('count').textContent = `${wanted.length} of ${rows.length} shown`;
    byId('pages').replaceChildren(...Array.from({ length: pageCount > 1 ? pageCount : 0 }, (_, number) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = number + 1;
      button.setAttribute('aria-label', `Page ${number + 1}`);
      if (number === page) button.setAttribute('aria-current', 'page');
      button.addEventListener('click', () => {
        page = number;
        show();
        byId('pages').children[number].focus({ preventScroll: true });
        table.scrollIntoView({ block: 'start' });
      });
      return button;
    }));
  }

  function sortBy(head) {
    const descending = head.getAttribute('aria-sort') === 'ascending';
    [...table.tHead.rows[0].cells].forEach(cell => cell.hasAttribute('aria-sort') && cell.setAttribute('aria-sort', 'none'));
    head.setAttribute('aria-sort', descending ? 'descending' : 'ascending');
    const textOf = row => row.cells[head.cellIndex].textContent.trim();
    const sorted = [...body.rows].sort((a, b) => textOf(a).localeCompare(textOf(b), undefined, { numeric: true, sensitivity: 'base' }));
    body.append(...(descending ? sorted.reverse() : sorted));
    page = 0;
    show();
  }

  table.tHead.addEventListener('click', event => {
    const button = event.target.closest('.sort');
    if (button) sortBy(button.closest('th'));
  });
  search.addEventListener('input', () => { page = 0; show(); });
  onlyDifferent?.addEventListener('change', () => { page = 0; show(); });
  show();
}

function setUpCopying() {
  document.addEventListener('click', async event => {
    const button = event.target.closest('[data-copy]');
    if (!button || button.dataset.busy) return;
    const before = button.textContent;
    button.dataset.busy = 'yes';
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      button.textContent = 'Copied';
    } catch {
      button.textContent = 'Not copied';
    }
    setTimeout(() => { button.textContent = before; delete button.dataset.busy; }, COPIED_SHOWN_FOR);
  });
}

function showLocalTimes() {
  document.querySelectorAll('time').forEach(time => {
    time.textContent = new Date(time.dateTime).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  });
}

function setUpChecking() {
  const button = byId('check-button');
  const text = byId('check-text');
  const finishedWhenLoaded = Number(document.body.dataset.finished);
  let timer;

  function describe(status) {
    if (status.doing === 'scan') return status.library ? `Checking ${status.library}, ${status.done} of ${status.total}` : 'Connecting to Plex';
    if (status.doing === 'air_dates') return status.total ? `Air dates, ${status.done} of ${status.total}` : 'Looking up air dates';
    return status.scan_wanted ? 'Starting' : '';
  }

  function isInUse() {
    return Boolean(byId('search')?.value) || document.activeElement?.matches('input[type=search], select');
  }

  function render(status) {
    const isNew = status.finished !== finishedWhenLoaded;
    if (isNew && !status.doing && !status.scan_wanted) {
      if (!isInUse()) return window.location.reload();
      text.textContent = 'New results: reload the page to see them';
    } else {
      text.textContent = describe(status);
    }
    button.disabled = status.scan_wanted;
    byId('bar').hidden = !status.doing;
    byId('bar-fill').style.width = status.total ? `${100 * status.done / status.total}%` : '0';
  }

  async function poll() {
    clearTimeout(timer);
    let wait = POLL_WHILE_IDLE;
    try {
      const answer = await fetch('/scan-progress');
      if (!answer.ok) throw new Error(answer.status);
      const status = await answer.json();
      render(status);
      if (status.doing || status.scan_wanted) wait = POLL_WHILE_WORKING;
    } catch {
      text.textContent = 'The app is not answering';
    }
    timer = setTimeout(poll, wait);
  }

  byId('check-form').addEventListener('submit', async event => {
    event.preventDefault();
    button.disabled = true;
    try {
      const answer = await fetch(event.target.action, { method: 'POST', body: new FormData(event.target) });
      if (!answer.ok) return window.location.reload();
    } catch {
      text.textContent = 'The app is not answering';
      button.disabled = false;
      return;
    }
    poll();
  });
  byId('pair')?.addEventListener('change', event => event.target.form.submit());
  poll();
}

showLocalTimes();
setUpList();
setUpCopying();
setUpChecking();
