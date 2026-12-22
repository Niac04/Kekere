const LIMITS = window.KEKERE;
const $ = id => document.getElementById(id);

// Builds an element. Text is always set as text, never HTML, so a strangely
// named file can not run code in the page.
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function formatBytes(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(2) + ' MB';
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// --- Messages and progress ---
function showMessage(text) {
  $('message').textContent = text;
  $('message').classList.toggle('hidden', !text);
  if (text) $('message').scrollIntoView({ block: 'nearest' });
}

let clock = null;

function showProgress(text, fraction) {
  $('progress').classList.remove('hidden');
  $('progress-text').textContent = text;
  const fill = $('progress-fill');
  fill.classList.toggle('busy', fraction === undefined);
  fill.style.width = fraction === undefined ? '' : `${Math.round(fraction * 100)}%`;
}

function hideProgress() {
  clearInterval(clock);
  $('progress').classList.add('hidden');
}

// Sends a form with upload progress, which fetch() can not report.
function send(url, formData, workingLabel) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.upload.onprogress = e => {
      if (e.lengthComputable) {
        showProgress(`Uploading ${formatBytes(e.loaded)} of ${formatBytes(e.total)}`, e.loaded / e.total);
      }
    };
    xhr.upload.onload = () => {
      const started = Date.now();
      const tick = () => {
        const s = Math.round((Date.now() - started) / 1000);
        showProgress(s < 8 ? workingLabel : `${workingLabel} ${s} seconds so far. Big files can take a minute or two.`);
      };
      tick();
      clearInterval(clock);
      clock = setInterval(tick, 1000);
    };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch (err) { /* handled below */ }
      if (data && xhr.status < 400) resolve(data);
      else if (data && data.error) reject(new Error(data.error));
      else if (xhr.status === 413) reject(new Error('That upload is too big for the server.'));
      else reject(new Error('The server took too long or was busy. Try a smaller file, or try again in a moment.'));
    };
    xhr.onerror = () => reject(new Error('The connection dropped. Your files are still selected, so just try again.'));
    xhr.send(formData);
  });
}

// --- Tabs ---
document.querySelectorAll('.mode-tab').forEach(tab => {
  tab.addEventListener('click', () => {
    document.querySelectorAll('.mode-tab').forEach(t => {
      const on = t === tab;
      t.classList.toggle('active', on);
      t.setAttribute('aria-pressed', on);
      $(`${t.dataset.mode}-mode`).classList.toggle('hidden', !on);
    });
    showMessage('');
    $('results').classList.add('hidden');
  });
});

// --- Results ---
let currentJob = null;

function showResults(data, items, downloadLabel) {
  currentJob = data.job_id;
  $('results-list').replaceChildren(...items);
  $('results-title').textContent = data.download_url ? 'Done' : 'That did not work';
  const link = $('download-link');
  link.classList.toggle('hidden', !data.download_url);
  $('delete-btn').classList.toggle('hidden', !data.download_url);
  $('keep-note').classList.toggle('hidden', !data.download_url);
  if (data.download_url) {
    link.href = data.download_url;
    link.textContent = downloadLabel;
  }
  $('results').classList.remove('hidden');
  $('results').scrollIntoView({ behavior: 'smooth', block: 'start' });
  $('results-title').focus({ preventScroll: true });
}

$('delete-btn').addEventListener('click', async () => {
  try {
    const res = await fetch(`/delete/${currentJob}`, { method: 'POST' });
    if (!res.ok || !(await res.json()).deleted) throw new Error();
    $('results').classList.add('hidden');
    $('results-list').replaceChildren();
    showMessage('');
    showProgress('Your files have been deleted from the server.', 1);
  } catch (err) {
    showMessage('Could not delete the files just now. They will still be removed automatically.');
  }
});

$('again-btn').addEventListener('click', () => {
  $('results').classList.add('hidden');
  window.scrollTo({ top: 0, behavior: 'smooth' });
});

function simpleResult(headline, stat) {
  const item = el('div', 'result-item');
  const name = el('div', 'result-name');
  name.append(el('span', '', headline));
  item.append(name);
  if (stat) {
    const stats = el('div', 'result-stats');
    stats.append(el('span', '', stat));
    item.append(stats);
  }
  return item;
}

// Tells the user what reaching their target size cost in quality.
const COST_TITLES = {
  none: 'No visible quality loss',
  mild: 'Target reached with a small quality cost',
  strong: 'Target reached, but quality dropped',
  extreme: 'Target reached, but this file may be hard to read',
};

function buildCostPanel(r) {
  const panel = document.createElement('div');
  panel.className = `cost-panel ${r.hit_target ? r.severity : 'extreme'}`;

  const title = document.createElement('p');
  title.className = 'cost-title';
  title.textContent = r.hit_target
    ? COST_TITLES[r.severity]
    : `${r.target_mb} MB is not possible for this PDF. This is the smallest it can go.`;
  panel.appendChild(title);

  if (r.cons.length) {
    const list = document.createElement('ul');
    r.cons.forEach(text => {
      const li = document.createElement('li');
      li.textContent = text;
      list.appendChild(li);
    });
    panel.appendChild(list);
  }

  if (r.sharp_bytes) {
    // Round up so the suggested target really does fit
    const suggestion = Math.ceil(r.sharp_bytes / 1e5) / 10;
    if (suggestion * 1e6 < r.before_bytes) {
      const tip = document.createElement('p');
      tip.className = 'cost-tip';
      tip.textContent = `Need the pages to stay as they are? Try a target of ${suggestion} MB. That is the smallest size that does not turn any page into a picture.`;
      panel.appendChild(tip);
    }
  }
  return panel;
}

function compressResult(r, showLinks) {
  const item = simpleResult(r.filename);
  if (r.error) {
    item.append(el('div', 'result-error', r.error));
    return item;
  }

  const track = el('div', 'squeeze-track');
  const fill = el('div', 'squeeze-fill');
  track.append(fill);
  const stats = el('div', 'result-stats');
  stats.append(
    el('span', '', `${formatBytes(r.before_bytes)} → ${formatBytes(r.after_bytes)}`),
    el('span', 'saved', r.saved_pct > 0 ? `${r.saved_pct}% smaller` : 'Already as small as this gets'),
  );
  item.append(track, stats);
  if (r.cons) item.append(buildCostPanel(r));

  const links = el('div', 'result-links');
  const look = el('a', '', 'Look at it first');
  look.href = `${r.download_url}?view=1`;
  look.target = '_blank';
  look.rel = 'noopener';
  links.append(look);
  if (showLinks) {
    const get = el('a', '', 'Download this one');
    get.href = r.download_url;
    links.append(get);
  }
  item.append(links);

  setTimeout(() => { fill.style.width = `${Math.max(100 - r.saved_pct, 4)}%`; }, 80);
  return item;
}

// --- One handler for all six tools ---
function setupTool({ name, multiple = false, minFiles = 1, ordered = false, working, label, extra, render }) {
  const prefix = name === 'compress' ? '' : `${name}-`;
  const zone = $(`${prefix}dropzone`);
  const input = $(`${prefix}file-input`);
  const listEl = $(`${prefix}file-list`);
  const btn = $(`${name}-btn`);
  const form = $(`${name}-form`);
  let files = [];
  let busy = false;

  // Checks everything before uploading, so nobody pays for a doomed upload.
  function add(incoming) {
    const problems = [];
    for (const f of incoming) {
      const isPdf = f.type === 'application/pdf' || /\.pdf$/i.test(f.name);
      if (!isPdf) { problems.push(`${f.name} is not a PDF.`); continue; }
      if (f.size > LIMITS.maxFileMb * 1048576) { problems.push(`${f.name} is over the ${LIMITS.maxFileMb}MB limit.`); continue; }
      if (!multiple) { files = [f]; continue; }
      if (files.some(x => x.name === f.name && x.size === f.size && x.lastModified === f.lastModified)) continue;
      if (files.length >= LIMITS.maxFiles) { problems.push(`Only ${LIMITS.maxFiles} files fit in one go, so ${f.name} was left out.`); continue; }
      if (files.reduce((sum, x) => sum + x.size, f.size) > LIMITS.maxTotalMb * 1048576 * 0.99) {
        problems.push(`${f.name} would take you over ${LIMITS.maxTotalMb}MB in total.`); continue;
      }
      files.push(f);
    }
    showMessage(problems.join(' '));
    renderList();
  }

  function move(i, step) {
    [files[i], files[i + step]] = [files[i + step], files[i]];
    renderList();
  }

  function rowButton(className, symbol, description, onClick) {
    const b = el('button', className, symbol);
    b.type = 'button';
    b.disabled = busy;
    b.setAttribute('aria-label', description);
    b.addEventListener('click', onClick);
    return b;
  }

  function renderList() {
    listEl.replaceChildren(...files.map((f, i) => {
      const row = el('div', 'file-row');
      const right = el('span', 'fright');
      right.append(el('span', 'fsize', formatBytes(f.size)));
      if (ordered && files.length > 1) {
        const up = rowButton('fmove', '↑', `Move ${f.name} up`, () => move(i, -1));
        const down = rowButton('fmove', '↓', `Move ${f.name} down`, () => move(i, 1));
        up.disabled = busy || i === 0;
        down.disabled = busy || i === files.length - 1;
        right.append(up, down);
      }
      right.append(rowButton('fremove', '×', `Remove ${f.name}`, () => { files.splice(i, 1); renderList(); }));
      row.append(el('span', 'fname', ordered ? `${i + 1}. ${f.name}` : f.name), right);
      return row;
    }));
    btn.disabled = busy || files.length < minFiles;
  }

  zone.addEventListener('click', () => { if (!busy) input.click(); });
  zone.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (!busy) input.click(); }
  });
  input.addEventListener('click', e => e.stopPropagation());
  zone.addEventListener('dragover', e => { e.preventDefault(); zone.classList.add('drag-over'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
  zone.addEventListener('drop', e => {
    e.preventDefault();
    zone.classList.remove('drag-over');
    if (!busy) add(Array.from(e.dataTransfer.files));
  });
  input.addEventListener('change', () => {
    add(Array.from(input.files));
    input.value = '';  // lets the same file be picked again after removing it
  });

  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (busy || files.length < minFiles) return;
    const formData = new FormData();
    files.forEach(f => formData.append('pdfs', f));
    if (extra) extra(formData);

    busy = true;
    renderList();
    btn.classList.add('working');
    btn.textContent = working;
    showMessage('');
    $('results').classList.add('hidden');
    showProgress('Starting upload', 0);
    try {
      render(await send(`/${name}`, formData, working));
    } catch (err) {
      showMessage(err.message);
    } finally {
      busy = false;
      hideProgress();
      btn.classList.remove('working');
      btn.textContent = label;
      renderList();
    }
  });
}

// A file dropped just outside the box would otherwise replace the whole page.
['dragover', 'drop'].forEach(type => window.addEventListener(type, e => e.preventDefault()));

// --- Small form behaviours ---
const targetEnabled = $('target-enabled');
const targetMb = $('target-mb');

function syncTarget() {
  const on = targetEnabled.checked;
  ['target-input-wrap', 'target-chips', 'target-hint'].forEach(id => $(id).classList.toggle('hidden', !on));
  targetMb.required = on;
  targetMb.disabled = !on;
  const presets = document.querySelector('#compress-form .preset-row');
  presets.style.opacity = on ? '0.4' : '1';
  presets.querySelectorAll('input').forEach(i => { i.disabled = on; });
}
targetEnabled.addEventListener('change', syncTarget);
syncTarget();

document.querySelectorAll('.chip').forEach(chip => {
  chip.addEventListener('click', () => { targetMb.value = chip.dataset.mb; });
});

function syncSplit() {
  const ranges = document.querySelector('input[name="split-mode-choice"]:checked').value === 'ranges';
  $('split-ranges-wrap').classList.toggle('hidden', !ranges);
  $('split-ranges').required = ranges;
}
document.querySelectorAll('input[name="split-mode-choice"]').forEach(r => r.addEventListener('change', syncSplit));
syncSplit();

document.querySelectorAll('.pw-toggle').forEach(btn => {
  btn.addEventListener('click', () => {
    const field = $(btn.dataset.for);
    const show = field.type === 'password';
    field.type = show ? 'text' : 'password';
    btn.textContent = show ? 'Hide' : 'Show';
  });
});

// --- The six tools ---
setupTool({
  name: 'compress', multiple: true, working: 'Squeezing…', label: 'Squeeze it',
  extra: fd => {
    if (targetEnabled.checked) fd.append('target_mb', targetMb.value);
    else fd.append('preset', document.querySelector('input[name="preset"]:checked').value);
  },
  render: data => {
    const good = data.results.filter(r => !r.error).length;
    showResults(data, data.results.map(r => compressResult(r, good > 1)), good > 1 ? 'Download all (.zip)' : 'Download');
  },
});

setupTool({
  name: 'merge', multiple: true, minFiles: 2, ordered: true, working: 'Merging…', label: 'Merge into one PDF',
  render: data => showResults(data,
    [simpleResult(`${data.files_merged} files merged into one PDF`, `Final size: ${formatBytes(data.after_bytes)}`)],
    'Download merged PDF'),
});

setupTool({
  name: 'split', working: 'Splitting…', label: 'Split it',
  extra: fd => {
    fd.append('mode', document.querySelector('input[name="split-mode-choice"]:checked').value);
    fd.append('ranges', $('split-ranges').value);
  },
  render: data => showResults(data, [simpleResult(`Split into ${plural(data.files_created, 'file')}`)],
    data.files_created > 1 ? 'Download all (.zip)' : 'Download'),
});

setupTool({
  name: 'rotate', working: 'Rotating…', label: 'Rotate it',
  extra: fd => {
    fd.append('angle', document.querySelector('input[name="rotate-angle"]:checked').value);
    fd.append('pages', $('rotate-pages').value || 'all');
  },
  render: data => showResults(data, [simpleResult(`Rotated ${data.pages_rotated} of ${plural(data.total_pages, 'page')}`)], 'Download'),
});

setupTool({
  name: 'protect', working: 'Locking…', label: 'Protect it',
  extra: fd => fd.append('password', $('protect-password').value),
  render: data => showResults(data, [simpleResult('Your file is now locked with a password')], 'Download'),
});

setupTool({
  name: 'unlock', working: 'Unlocking…', label: 'Unlock it',
  extra: fd => fd.append('password', $('unlock-password').value),
  render: data => showResults(data, [simpleResult('Password removed')], 'Download'),
});
