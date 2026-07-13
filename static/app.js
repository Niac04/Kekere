// --- Mode tab switching ---
const modeTabs = document.querySelectorAll('.mode-tab');
const modePanels = {
  compress: document.getElementById('compress-mode'),
  merge: document.getElementById('merge-mode'),
  split: document.getElementById('split-mode'),
  rotate: document.getElementById('rotate-mode'),
  protect: document.getElementById('protect-mode'),
  unlock: document.getElementById('unlock-mode'),
};

modeTabs.forEach(tab => {
  tab.addEventListener('click', () => {
    modeTabs.forEach(t => t.classList.remove('active'));
    tab.classList.add('active');
    const mode = tab.dataset.mode;
    Object.entries(modePanels).forEach(([name, panel]) => {
      panel.classList.toggle('hidden', name !== mode);
    });
    resultsSection.classList.add('hidden');
  });
});

// --- Target size toggle ---
const targetEnabled = document.getElementById('target-enabled');
const targetInputWrap = document.getElementById('target-input-wrap');
const targetMbInput = document.getElementById('target-mb');
const presetRow = document.querySelector('.preset-row');

targetEnabled.addEventListener('change', () => {
  targetInputWrap.classList.toggle('hidden', !targetEnabled.checked);
  presetRow.style.opacity = targetEnabled.checked ? '0.4' : '1';
  presetRow.style.pointerEvents = targetEnabled.checked ? 'none' : 'auto';
});

// --- Shared helpers ---
function formatBytes(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(2) + ' MB';
}

const resultsSection = document.getElementById('results');
const resultsList = document.getElementById('results-list');
const downloadLink = document.getElementById('download-link');

// --- Compress mode ---
const dropzone = document.getElementById('dropzone');
const fileInput = document.getElementById('file-input');
const fileListEl = document.getElementById('file-list');
const compressBtn = document.getElementById('compress-btn');
const form = document.getElementById('compress-form');

let selectedFiles = [];

function renderFileList() {
  fileListEl.innerHTML = '';
  selectedFiles.forEach((f, i) => {
    const row = document.createElement('div');
    row.className = 'file-row';
    row.innerHTML = `
      <span class="fname">${f.name}</span>
      <span class="fright">
        <span class="fsize">${formatBytes(f.size)}</span>
        <button type="button" class="fremove" data-index="${i}" aria-label="Remove ${f.name}">×</button>
      </span>
    `;
    fileListEl.appendChild(row);
  });
  fileListEl.querySelectorAll('.fremove').forEach(btn => {
    btn.addEventListener('click', () => {
      const idx = parseInt(btn.dataset.index, 10);
      selectedFiles.splice(idx, 1);
      renderFileList();
    });
  });
  compressBtn.disabled = selectedFiles.length === 0;
}

dropzone.addEventListener('click', () => fileInput.click());
dropzone.addEventListener('dragover', (e) => { e.preventDefault(); dropzone.classList.add('drag-over'); });
dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag-over'));
dropzone.addEventListener('drop', (e) => {
  e.preventDefault();
  dropzone.classList.remove('drag-over');
  selectedFiles = Array.from(e.dataTransfer.files).filter(f => f.type === 'application/pdf');
  renderFileList();
});
fileInput.addEventListener('change', () => {
  selectedFiles = Array.from(fileInput.files);
  renderFileList();
});

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (selectedFiles.length === 0) return;

  const formData = new FormData();
  selectedFiles.forEach(f => formData.append('pdfs', f));

  if (targetEnabled.checked && targetMbInput.value) {
    formData.append('target_mb', targetMbInput.value);
  } else {
    const preset = form.querySelector('input[name="preset"]:checked').value;
    formData.append('preset', preset);
  }

  compressBtn.disabled = true;
  compressBtn.classList.add('working');
  compressBtn.textContent = 'Squeezing…';

  try {
    const res = await fetch('/compress', { method: 'POST', body: formData });
    const data = await res.json();
    if (!res.ok) { alert(data.error || 'Something went wrong.'); return; }
    showCompressResults(data);
  } catch (err) {
    alert('Upload failed. Check your connection and try again.');
  } finally {
    compressBtn.disabled = false;
    compressBtn.classList.remove('working');
    compressBtn.textContent = 'Squeeze it';
  }
});

function showCompressResults(data) {
  resultsList.innerHTML = '';
  resultsSection.classList.remove('hidden');

  data.results.forEach(r => {
    const item = document.createElement('div');
    item.className = 'result-item';

    if (r.error) {
      item.innerHTML = `<div class="result-name"><span>${r.filename}</span></div><div class="result-error">${r.error}</div>`;
      resultsList.appendChild(item);
      return;
    }

    item.innerHTML = `
      <div class="result-name"><span>${r.filename}</span></div>
      <div class="squeeze-track"><div class="squeeze-fill" style="width:100%"></div></div>
      <div class="result-stats">
        <span>${formatBytes(r.before_bytes)} → ${formatBytes(r.after_bytes)}</span>
        <span class="saved">−${r.saved_pct}%</span>
      </div>
      ${r.note ? `<div class="result-error" style="margin-top:6px;color:var(--cream-dim);">${r.note}</div>` : ''}
    `;
    resultsList.appendChild(item);

    const fill = item.querySelector('.squeeze-fill');
    const remainingPct = Math.max(100 - r.saved_pct, 4);
    requestAnimationFrame(() => { setTimeout(() => { fill.style.width = remainingPct + '%'; }, 80); });
  });

  if (data.download_url) {
    downloadLink.href = data.download_url;
    downloadLink.style.display = 'block';
    downloadLink.textContent = 'Download';
  } else {
    downloadLink.style.display = 'none';
  }
  resultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// --- Merge mode ---
const mergeDropzone = document.getElementById('merge-dropzone');
const mergeFileInput = document.getElementById('merge-file-input');
const mergeFileListEl = document.getElementById('merge-file-list');
const mergeBtn = document.getElementById('merge-btn');
const mergeForm = document.getElementById('merge-form');

let mergeFiles = [];

function renderMergeFileList() {
  mergeFileListEl.innerHTML = '';
  mergeFiles.forEach((f, i) => {
    const row = document.createElement('div');
    row.className = 'file-row';
    row.innerHTML = `
      <span class="fname">${i + 1}. ${f.name}</span>
      <span class="fright">
        <span class="fsize">${formatBytes(f.size)}</span>
        <button type="button" class="fremove" data-index="${i}" aria-label="Remove ${f.name}">×</button>
      </span>
    `;
    mergeFileListEl.appendChild(row);
  });
  mergeFileListEl.querySelectorAll('.fremove').forEach(btn => {
    btn.addEventListener('click', () => {
      const idx = parseInt(btn.dataset.index, 10);
      mergeFiles.splice(idx, 1);
      renderMergeFileList();
    });
  });
  mergeBtn.disabled = mergeFiles.length < 2;
}

mergeDropzone.addEventListener('click', () => mergeFileInput.click());
mergeDropzone.addEventListener('dragover', (e) => { e.preventDefault(); mergeDropzone.classList.add('drag-over'); });
mergeDropzone.addEventListener('dragleave', () => mergeDropzone.classList.remove('drag-over'));
mergeDropzone.addEventListener('drop', (e) => {
  e.preventDefault();
  mergeDropzone.classList.remove('drag-over');
  mergeFiles = Array.from(e.dataTransfer.files).filter(f => f.type === 'application/pdf');
  renderMergeFileList();
});
mergeFileInput.addEventListener('change', () => {
  mergeFiles = Array.from(mergeFileInput.files);
  renderMergeFileList();
});

mergeForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (mergeFiles.length < 2) return;

  const formData = new FormData();
  mergeFiles.forEach(f => formData.append('pdfs', f));

  mergeBtn.disabled = true;
  mergeBtn.classList.add('working');
  mergeBtn.textContent = 'Merging…';

  try {
    const res = await fetch('/merge', { method: 'POST', body: formData });
    const data = await res.json();
    if (!res.ok) { alert(data.error || 'Something went wrong.'); return; }
    showMergeResults(data);
  } catch (err) {
    alert('Upload failed. Check your connection and try again.');
  } finally {
    mergeBtn.disabled = false;
    mergeBtn.classList.remove('working');
    mergeBtn.textContent = 'Merge into one PDF';
  }
});

function showMergeResults(data) {
  resultsList.innerHTML = '';
  resultsSection.classList.remove('hidden');

  const item = document.createElement('div');
  item.className = 'result-item';
  item.innerHTML = `
    <div class="result-name"><span>${data.files_merged} files merged into one PDF</span></div>
    <div class="result-stats"><span>Final size: ${formatBytes(data.after_bytes)}</span></div>
  `;
  resultsList.appendChild(item);

  downloadLink.href = data.download_url;
  downloadLink.style.display = 'block';
  downloadLink.textContent = 'Download merged PDF';
  resultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// --- Generic single-file tool handler (used by Split, Rotate, Protect, Unlock) ---
function setupSingleFileTool({ dropzoneId, fileInputId, fileListId, btnId, formId, endpoint, collectExtraFormData, renderResult, workingLabel, idleLabel }) {
  const dz = document.getElementById(dropzoneId);
  const input = document.getElementById(fileInputId);
  const listEl = document.getElementById(fileListId);
  const btn = document.getElementById(btnId);
  const formEl = document.getElementById(formId);

  let file = null;

  function render() {
    listEl.innerHTML = '';
    if (file) {
      const row = document.createElement('div');
      row.className = 'file-row';
      row.innerHTML = `
        <span class="fname">${file.name}</span>
        <span class="fright">
          <span class="fsize">${formatBytes(file.size)}</span>
          <button type="button" class="fremove" aria-label="Remove ${file.name}">×</button>
        </span>
      `;
      listEl.appendChild(row);
      row.querySelector('.fremove').addEventListener('click', () => {
        file = null;
        input.value = '';
        render();
      });
    }
    btn.disabled = !file;
  }

  dz.addEventListener('click', () => input.click());
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('drag-over'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('drag-over'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault();
    dz.classList.remove('drag-over');
    const dropped = Array.from(e.dataTransfer.files).filter(f => f.type === 'application/pdf');
    if (dropped.length) { file = dropped[0]; render(); }
  });
  input.addEventListener('change', () => {
    if (input.files.length) { file = input.files[0]; render(); }
  });

  formEl.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!file) return;

    const formData = new FormData();
    formData.append('pdfs', file);
    collectExtraFormData(formData);

    btn.disabled = true;
    btn.classList.add('working');
    btn.textContent = workingLabel;

    try {
      const res = await fetch(endpoint, { method: 'POST', body: formData });
      const data = await res.json();
      if (!res.ok) { alert(data.error || 'Something went wrong.'); return; }
      renderResult(data);
    } catch (err) {
      alert('Upload failed. Check your connection and try again.');
    } finally {
      btn.disabled = false;
      btn.classList.remove('working');
      btn.textContent = idleLabel;
    }
  });
}

function showSimpleResult(headline, statLine, downloadUrl, downloadLabel) {
  resultsList.innerHTML = '';
  resultsSection.classList.remove('hidden');

  const item = document.createElement('div');
  item.className = 'result-item';
  item.innerHTML = `
    <div class="result-name"><span>${headline}</span></div>
    ${statLine ? `<div class="result-stats"><span>${statLine}</span></div>` : ''}
  `;
  resultsList.appendChild(item);

  downloadLink.href = downloadUrl;
  downloadLink.style.display = 'block';
  downloadLink.textContent = downloadLabel;
  resultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// --- Split ---
const splitRangesWrap = document.getElementById('split-ranges-wrap');
document.querySelectorAll('input[name="split-mode-choice"]').forEach(radio => {
  radio.addEventListener('change', () => {
    const isRanges = document.querySelector('input[name="split-mode-choice"]:checked').value === 'ranges';
    splitRangesWrap.classList.toggle('hidden', !isRanges);
  });
});

setupSingleFileTool({
  dropzoneId: 'split-dropzone',
  fileInputId: 'split-file-input',
  fileListId: 'split-file-list',
  btnId: 'split-btn',
  formId: 'split-form',
  endpoint: '/split',
  workingLabel: 'Splitting…',
  idleLabel: 'Split it',
  collectExtraFormData: (formData) => {
    const mode = document.querySelector('input[name="split-mode-choice"]:checked').value;
    formData.append('mode', mode);
    if (mode === 'ranges') {
      formData.append('ranges', document.getElementById('split-ranges').value);
    }
  },
  renderResult: (data) => {
    showSimpleResult(
      `Split into ${data.files_created} file${data.files_created === 1 ? '' : 's'}`,
      null,
      data.download_url,
      data.files_created > 1 ? 'Download all (.zip)' : 'Download'
    );
  },
});

// --- Rotate ---
setupSingleFileTool({
  dropzoneId: 'rotate-dropzone',
  fileInputId: 'rotate-file-input',
  fileListId: 'rotate-file-list',
  btnId: 'rotate-btn',
  formId: 'rotate-form',
  endpoint: '/rotate',
  workingLabel: 'Rotating…',
  idleLabel: 'Rotate it',
  collectExtraFormData: (formData) => {
    const angle = document.querySelector('input[name="rotate-angle"]:checked').value;
    formData.append('angle', angle);
    formData.append('pages', document.getElementById('rotate-pages').value || 'all');
  },
  renderResult: (data) => {
    showSimpleResult(
      `Rotated ${data.pages_rotated} of ${data.total_pages} pages`,
      null,
      data.download_url,
      'Download'
    );
  },
});

// --- Protect ---
setupSingleFileTool({
  dropzoneId: 'protect-dropzone',
  fileInputId: 'protect-file-input',
  fileListId: 'protect-file-list',
  btnId: 'protect-btn',
  formId: 'protect-form',
  endpoint: '/protect',
  workingLabel: 'Locking…',
  idleLabel: 'Protect it',
  collectExtraFormData: (formData) => {
    formData.append('password', document.getElementById('protect-password').value);
  },
  renderResult: (data) => {
    showSimpleResult('File is now password-protected', null, data.download_url, 'Download');
  },
});

// --- Unlock ---
setupSingleFileTool({
  dropzoneId: 'unlock-dropzone',
  fileInputId: 'unlock-file-input',
  fileListId: 'unlock-file-list',
  btnId: 'unlock-btn',
  formId: 'unlock-form',
  endpoint: '/unlock',
  workingLabel: 'Unlocking…',
  idleLabel: 'Unlock it',
  collectExtraFormData: (formData) => {
    formData.append('password', document.getElementById('unlock-password').value);
  },
  renderResult: (data) => {
    showSimpleResult('Password removed', null, data.download_url, 'Download');
  },
});
