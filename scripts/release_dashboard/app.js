/*
 * Copyright (c) 2026 Szymon Wolarz
 * Licensed under the MIT License. See LICENSE file in the project root for full license information.
 */

(function () {
  'use strict';

  const state = {
    review: null,
    channels: {},
    sections: {},
    extraCards: {},
    submitting: false,
    submitted: false
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function sanitizeDashes(str) {
    return String(str || '').replace(/\u2014/g, '-').replace(/\u2013/g, '-');
  }

  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function extractMarkdownFromReleasePayload(rawText) {
    const trimmed = String(rawText || '').trim();
    if (!trimmed) return '';
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try {
        const parsed = JSON.parse(trimmed);
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
          if (typeof parsed.markdown === 'string' && parsed.markdown.trim()) {
            return sanitizeDashes(parsed.markdown.trim());
          }
          if (typeof parsed.body === 'string' && parsed.body.trim()) {
            return sanitizeDashes(parsed.body.trim());
          }
          const items = parsed.changes || parsed.notes;
          if (Array.isArray(items)) {
            return items.map(function (it) { return '- ' + sanitizeDashes(String(it).trim()); }).join('\n');
          }
        } else if (Array.isArray(parsed)) {
          return parsed.map(function (it) { return '- ' + sanitizeDashes(String(it).trim()); }).join('\n');
        }
      } catch (_) {
        // Fall through to plain Markdown/text rendering
      }
    }
    return sanitizeDashes(rawText);
  }

  function renderInlineMd(text) {
    let raw = sanitizeDashes(text).trim();
    if (!raw) return '';
    const tokens = [];
    function stash(html) {
      const idx = tokens.length;
      tokens.push(html);
      return '\x00TOK' + idx + '\x00';
    }

    raw = raw.replace(/`([^`\n]+)`/g, function (_, code) {
      return stash('<code>' + escapeHtml(code.trim()) + '</code>');
    });

    raw = raw.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, function (_, lbl, href) {
      if (!/^(https?:\/\/|mailto:|\/)/i.test(href)) return escapeHtml(lbl);
      return stash('<a href="' + escapeHtml(href) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(lbl.trim()) + '</a>');
    });

    let out = escapeHtml(raw);
    out = out.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    out = out.replace(/(?<!\*)\*([^*\n]+?)\*(?!\*)/g, '<em>$1</em>');
    tokens.forEach(function (frag, idx) {
      out = out.replace('\x00TOK' + idx + '\x00', frag);
    });
    return out;
  }

  function renderMarkdownHtml(rawInput) {
    const text = extractMarkdownFromReleasePayload(rawInput);
    if (!text.trim()) {
      return '<p style="color:#8f96a0;">(Brak treści do wyświetlenia)</p>';
    }
    const lines = text.split(/\r?\n/);
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();
      if (!trimmed) {
        i += 1;
        continue;
      }
      if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
        out.push('<hr />');
        i += 1;
        continue;
      }
      const hdr = trimmed.match(/^(#{1,3})\s+(.+)$/);
      if (hdr) {
        const lvl = hdr[1].length;
        out.push('<h' + lvl + '>' + renderInlineMd(hdr[2]) + '</h' + lvl + '>');
        i += 1;
        continue;
      }
      if (trimmed.startsWith('>')) {
        const qLines = [];
        while (i < lines.length && lines[i].trim().startsWith('>')) {
          const part = lines[i].trim().slice(1).trim();
          if (part) qLines.push(renderInlineMd(part));
          i += 1;
        }
        const isWarn = /^(warning|important|caution|breaking|uwaga)\b/i.test(qLines.join(' '));
        out.push('<blockquote class="' + (isWarn ? 'warn' : '') + '">' + qLines.join('<br />') + '</blockquote>');
        continue;
      }
      if (/^(\s*)[-*]\s+(.+)$/.test(line)) {
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(/^(\s*)[-*]\s+(.+)$/);
          if (!m) break;
          items.push('<li>' + renderInlineMd(m[2]) + '</li>');
          i += 1;
        }
        out.push('<ul>' + items.join('') + '</ul>');
        continue;
      }
      if (/^(\s*)\d+\.\s+(.+)$/.test(line)) {
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(/^(\s*)\d+\.\s+(.+)$/);
          if (!m) break;
          items.push('<li>' + renderInlineMd(m[2]) + '</li>');
          i += 1;
        }
        out.push('<ol>' + items.join('') + '</ol>');
        continue;
      }
      const para = [];
      while (i < lines.length) {
        const cur = lines[i];
        const ct = cur.trim();
        if (!ct || /^(#{1,3}\s|>|[-*]\s|\d+\.\s|-{3,}$|\*{3,}$)/.test(ct)) break;
        para.push(renderInlineMd(ct));
        i += 1;
      }
      if (para.length) {
        out.push('<p>' + para.join('<br />') + '</p>');
      }
    }
    return out.join('\n');
  }

  function buildOkToggle(initialOk, onChange) {
    const label = el('label', 'ok-toggle' + (initialOk ? ' checked' : ''));
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = Boolean(initialOk);
    const span = el('span', '', initialOk ? 'OK' : 'Oznacz OK');
    input.addEventListener('change', function () {
      const checked = input.checked;
      label.classList.toggle('checked', checked);
      span.textContent = checked ? 'OK' : 'Oznacz OK';
      onChange(checked);
    });
    label.appendChild(input);
    label.appendChild(span);
    return {
      node: label,
      setChecked: function (val) {
        input.checked = Boolean(val);
        label.classList.toggle('checked', input.checked);
        span.textContent = input.checked ? 'OK' : 'Oznacz OK';
      }
    };
  }

  function updateLiveStats() {
    const channelIds = Object.keys(state.channels);
    const sectionIds = Object.keys(state.sections);
    const extraIds = Object.keys(state.extraCards);

    let okCount = 0;
    let totalCount = channelIds.length + sectionIds.length + extraIds.length;
    let editedCount = 0;
    let notesCount = 0;

    channelIds.forEach(function (id) {
      const ch = state.channels[id];
      if (ch.ok) okCount += 1;
      if (ch.edited !== ch.original) editedCount += 1;
      if (ch.notes.trim()) notesCount += 1;
    });
    sectionIds.forEach(function (id) {
      const sec = state.sections[id];
      if (sec.ok) okCount += 1;
      if (sec.notes.trim()) notesCount += 1;
    });
    extraIds.forEach(function (id) {
      const ex = state.extraCards[id];
      if (ex.ok) okCount += 1;
      if (ex.editable && ex.edited !== ex.original) editedCount += 1;
      if (ex.notes.trim()) notesCount += 1;
    });

    const genNotes = (document.getElementById('generalNotesInput').value || '').trim();
    if (genNotes) notesCount += 1;

    document.getElementById('statOk').textContent = String(okCount);
    document.getElementById('statTotal').textContent = String(totalCount);
    document.getElementById('statEdited').textContent = String(editedCount);
    document.getElementById('statNotes').textContent = String(notesCount);

    const summaryEl = document.getElementById('decisionSummaryLine');
    summaryEl.textContent =
      'OK: ' + okCount + '/' + totalCount + ' | Edytowane: ' + editedCount + ' | Uwagi: ' + notesCount;
  }

  function renderChannelCard(ch) {
    const id = ch.id;
    const orig = String(ch.content || '');
    const format = String(ch.format || 'markdown').toLowerCase();
    const showPreview = Boolean(ch.render_preview !== false && (format === 'markdown' || format === 'json'));

    state.channels[id] = {
      id: id,
      label: ch.label || id,
      target_file: ch.target_file || '',
      format: format,
      original: orig,
      edited: orig,
      ok: Boolean(ch.ok),
      notes: String(ch.notes || '')
    };

    const card = el('article', 'review-card');
    card.dataset.channelId = id;
    if (state.channels[id].ok) card.classList.add('is-ok');

    const header = el('div', 'card-header');
    const titleGroup = el('div', 'card-title-group');
    const titleRow = el('div', 'card-title-row');
    titleRow.appendChild(el('h3', '', ch.label || id));
    if (ch.target_file) {
      titleRow.appendChild(el('span', 'target-badge', ch.target_file));
    }
    titleRow.appendChild(el('span', 'pill pill-muted', format.toUpperCase()));
    const modBadge = el('span', 'pill pill-modified hidden', 'Zmodyfikowano');
    titleRow.appendChild(modBadge);
    titleGroup.appendChild(titleRow);

    if (ch.description) {
      titleGroup.appendChild(el('div', 'card-desc', ch.description));
    }

    const controls = el('div', 'card-controls');
    const copyBtn = el('button', 'btn btn-sm btn-ghost', 'Kopiuj');
    copyBtn.type = 'button';
    const revertBtn = el('button', 'btn btn-sm btn-ghost', 'Przywróć oryginał');
    revertBtn.type = 'button';
    revertBtn.disabled = true;

    const okToggle = buildOkToggle(state.channels[id].ok, function (checked) {
      state.channels[id].ok = checked;
      card.classList.toggle('is-ok', checked);
      updateLiveStats();
    });
    state.channels[id]._setOk = okToggle.setChecked;
    state.channels[id]._card = card;

    controls.appendChild(copyBtn);
    controls.appendChild(revertBtn);
    controls.appendChild(okToggle.node);
    header.appendChild(titleGroup);
    header.appendChild(controls);
    card.appendChild(header);

    const body = el('div', 'card-body');

    const editorGrid = el('div', 'editor-grid' + (showPreview ? ' has-preview' : ' mode-edit-only'));
    if (showPreview) {
      const tabs = el('div', 'mode-tabs');
      const tabSplit = el('button', 'mode-tab active', 'Edycja + Podgląd');
      const tabEdit = el('button', 'mode-tab', 'Tylko edycja');
      const tabPrev = el('button', 'mode-tab', 'Tylko podgląd');
      [tabSplit, tabEdit, tabPrev].forEach(function (btn) { btn.type = 'button'; });

      function setMode(mode) {
        [tabSplit, tabEdit, tabPrev].forEach(function (b) { b.classList.remove('active'); });
        editorGrid.classList.remove('mode-edit-only', 'mode-preview-only');
        if (mode === 'split') {
          tabSplit.classList.add('active');
        } else if (mode === 'edit') {
          tabEdit.classList.add('active');
          editorGrid.classList.add('mode-edit-only');
          autoSizeTextarea(textarea);
        } else {
          tabPrev.classList.add('active');
          editorGrid.classList.add('mode-preview-only');
        }
        if (mode === 'split') autoSizeTextarea(textarea);
      }
      tabSplit.addEventListener('click', function () { setMode('split'); });
      tabEdit.addEventListener('click', function () { setMode('edit'); });
      tabPrev.addEventListener('click', function () { setMode('preview'); });
      tabs.appendChild(tabSplit);
      tabs.appendChild(tabEdit);
      tabs.appendChild(tabPrev);
      body.appendChild(tabs);
    }

    const editorPane = el('div', 'editor-pane');
    const editorLabel = el('div', 'pane-label');
    editorLabel.appendChild(el('span', '', 'Treść (możesz edytować na miejscu)'));
    const textarea = document.createElement('textarea');
    textarea.className = 'channel-textarea';
    textarea.value = orig;
    textarea.setAttribute('aria-label', 'Edycja tekstu: ' + (ch.label || id));
    editorPane.appendChild(editorLabel);
    editorPane.appendChild(textarea);
    editorGrid.appendChild(editorPane);

    let previewBox = null;
    if (showPreview) {
      const previewPane = el('div', 'preview-pane');
      const previewLabel = el('div', 'pane-label');
      previewLabel.appendChild(el('span', '', 'Podgląd formatowania'));
      previewBox = el('div', 'md-preview');
      previewBox.innerHTML = renderMarkdownHtml(orig);
      previewPane.appendChild(previewLabel);
      previewPane.appendChild(previewBox);
      editorGrid.appendChild(previewPane);
    }
    body.appendChild(editorGrid);

    const metaBar = el('div', 'card-meta-bar');
    const charStats = el('span', '');
    const diffStatus = el('span', '', 'Bez zmian względem wersji przygotowanej przez agenta');

    function autoSizeTextarea(ta) {
      if (!ta) return;
      ta.style.height = 'auto';
      ta.style.height = Math.max(180, ta.scrollHeight + 4) + 'px';
    }

    function refreshChannelMeta() {
      const cur = textarea.value;
      state.channels[id].edited = cur;
      const linesCount = cur ? cur.split(/\r?\n/).length : 0;
      charStats.textContent = cur.length + ' znaków | ' + linesCount + ' wierszy';

      const changed = cur !== orig;
      card.classList.toggle('is-modified', changed);
      modBadge.classList.toggle('hidden', !changed);
      revertBtn.disabled = !changed;
      if (changed) {
        const delta = cur.length - orig.length;
        const sign = delta >= 0 ? '+' : '';
        diffStatus.textContent = 'Zmodyfikowano ręcznie (' + sign + delta + ' znaków)';
        diffStatus.className = 'diff-pill-changed';
      } else {
        diffStatus.textContent = 'Bez zmian względem wersji przygotowanej przez agenta';
        diffStatus.className = '';
      }
      if (previewBox) {
        previewBox.innerHTML = renderMarkdownHtml(cur);
      }
      autoSizeTextarea(textarea);
      updateLiveStats();
    }

    textarea.addEventListener('input', refreshChannelMeta);
    revertBtn.addEventListener('click', function () {
      textarea.value = orig;
      refreshChannelMeta();
    });
    copyBtn.addEventListener('click', function () {
      const txt = textarea.value;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(function () {
          copyBtn.textContent = 'Skopiowano!';
          setTimeout(function () { copyBtn.textContent = 'Kopiuj'; }, 1400);
        }).catch(function () {
          textarea.select();
          document.execCommand('copy');
          copyBtn.textContent = 'Skopiowano!';
          setTimeout(function () { copyBtn.textContent = 'Kopiuj'; }, 1400);
        });
      } else {
        textarea.select();
        document.execCommand('copy');
        copyBtn.textContent = 'Skopiowano!';
        setTimeout(function () { copyBtn.textContent = 'Kopiuj'; }, 1400);
      }
    });

    metaBar.appendChild(charStats);
    metaBar.appendChild(diffStatus);
    body.appendChild(metaBar);

    const notesWrap = el('div', 'card-notes-wrap');
    const notesLbl = el('label', 'field-label', 'Uwagi / poprawki do tego kanału');
    const notesInput = document.createElement('textarea');
    notesInput.className = 'notes-input';
    notesInput.rows = 2;
    notesInput.value = state.channels[id].notes;
    notesInput.placeholder = 'Wpisz uwagi dla agenta dotyczące tego tekstu (opcjonalnie)...';
    notesInput.addEventListener('input', function () {
      state.channels[id].notes = notesInput.value;
      updateLiveStats();
    });
    notesWrap.appendChild(notesLbl);
    notesWrap.appendChild(notesInput);
    body.appendChild(notesWrap);

    card.appendChild(body);
    refreshChannelMeta();
    requestAnimationFrame(function () { autoSizeTextarea(textarea); });
    return card;
  }

  function renderSectionDiffCard(sec) {
    const id = sec.id;
    const initialSplit = Math.min(100, Math.max(0, Number(sec.initial_split ?? 50)));
    state.sections[id] = {
      id: id,
      title: sec.title || id,
      ok: Boolean(sec.ok),
      notes: String(sec.notes || ''),
      split: initialSplit
    };

    const card = el('article', 'review-card');
    card.dataset.sectionId = id;
    if (state.sections[id].ok) card.classList.add('is-ok');

    const header = el('div', 'card-header');
    const titleGroup = el('div', 'card-title-group');
    const titleRow = el('div', 'card-title-row');
    titleRow.appendChild(el('h3', '', sec.title || id));
    if (sec.page_url) {
      const link = el('a', 'target-badge', 'Podgląd podstrony ->');
      link.href = sec.page_url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      titleRow.appendChild(link);
    }
    titleGroup.appendChild(titleRow);
    if (sec.description) {
      titleGroup.appendChild(el('div', 'card-desc', sec.description));
    }

    const controls = el('div', 'card-controls');
    const okToggle = buildOkToggle(state.sections[id].ok, function (checked) {
      state.sections[id].ok = checked;
      card.classList.toggle('is-ok', checked);
      updateLiveStats();
    });
    state.sections[id]._setOk = okToggle.setChecked;
    state.sections[id]._card = card;
    controls.appendChild(okToggle.node);

    header.appendChild(titleGroup);
    header.appendChild(controls);
    card.appendChild(header);

    const body = el('div', 'card-body');
    const beforeLabelText = sec.before_label || 'Before';
    const afterLabelText = sec.after_label || 'After';

    const toolbar = el('div', 'diff-toolbar');
    const presets = el('div', 'diff-presets');
    const btnBefore = el('button', 'btn btn-sm btn-ghost', 'Pokaż ' + beforeLabelText + ' (100%)');
    const btnMid = el('button', 'btn btn-sm btn-ghost', '50 / 50');
    const btnAfter = el('button', 'btn btn-sm btn-ghost', 'Pokaż ' + afterLabelText + ' (0%)');
    const btnToggleMode = el('button', 'btn btn-sm btn-ghost', 'Widok obok siebie');
    [btnBefore, btnMid, btnAfter, btnToggleMode].forEach(function (b) { b.type = 'button'; });
    presets.appendChild(btnBefore);
    presets.appendChild(btnMid);
    presets.appendChild(btnAfter);
    presets.appendChild(btnToggleMode);

    const splitReadout = el('span', 'diff-split-readout', 'Suwak: ' + initialSplit + '%');
    toolbar.appendChild(presets);
    toolbar.appendChild(splitReadout);
    body.appendChild(toolbar);

    const sliderViewWrap = el('div', '');
    const sideBySideWrap = el('div', 'side-by-side-grid hidden');

    if (sec.before_url && sec.after_url) {
      const stage = el('div', 'ba-stage');
      stage.style.setProperty('--split', initialSplit + '%');

      const afterWrap = el('div', 'ba-after-wrap');
      const afterImg = document.createElement('img');
      afterImg.className = 'ba-img';
      afterImg.src = sec.after_url;
      afterImg.alt = afterLabelText + ': ' + (sec.title || id);
      afterWrap.appendChild(afterImg);

      const beforeWrap = el('div', 'ba-before-wrap');
      const beforeImg = document.createElement('img');
      beforeImg.className = 'ba-img';
      beforeImg.src = sec.before_url;
      beforeImg.alt = beforeLabelText + ': ' + (sec.title || id);
      beforeWrap.appendChild(beforeImg);

      const badgeBefore = el('span', 'ba-badge ba-badge-before', beforeLabelText);
      const badgeAfter = el('span', 'ba-badge ba-badge-after', afterLabelText);
      const divider = el('div', 'ba-divider');
      const handle = el('div', 'ba-handle');
      handle.setAttribute('role', 'slider');
      handle.setAttribute('tabindex', '0');
      handle.setAttribute('aria-label', 'Suwak porównania ' + beforeLabelText + ' / ' + afterLabelText);
      handle.setAttribute('aria-valuemin', '0');
      handle.setAttribute('aria-valuemax', '100');
      handle.setAttribute('aria-valuenow', String(initialSplit));
      handle.innerHTML =
        '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">' +
        '<path stroke-linecap="round" stroke-linejoin="round" d="M8 9l-3 3 3 3M16 9l3 3-3 3" />' +
        '</svg>';

      stage.appendChild(afterWrap);
      stage.appendChild(beforeWrap);
      stage.appendChild(badgeBefore);
      stage.appendChild(badgeAfter);
      stage.appendChild(divider);
      stage.appendChild(handle);
      sliderViewWrap.appendChild(stage);

      function syncStageMinHeight() {
        const h1 = afterImg.getBoundingClientRect().height || 0;
        const h2 = beforeImg.getBoundingClientRect().height || 0;
        const maxH = Math.max(h1, h2);
        if (maxH > 0) stage.style.minHeight = Math.ceil(maxH) + 'px';
      }
      afterImg.addEventListener('load', syncStageMinHeight);
      beforeImg.addEventListener('load', syncStageMinHeight);
      window.addEventListener('resize', syncStageMinHeight);

      const rangeBar = el('div', 'ba-range-bar');
      rangeBar.appendChild(el('span', '', afterLabelText));
      const rangeInput = document.createElement('input');
      rangeInput.type = 'range';
      rangeInput.min = '0';
      rangeInput.max = '100';
      rangeInput.value = String(initialSplit);
      rangeInput.className = 'ba-range-input';
      rangeInput.setAttribute('aria-label', 'Pozycja suwaka ' + (sec.title || id));
      rangeBar.appendChild(rangeInput);
      rangeBar.appendChild(el('span', '', beforeLabelText));
      sliderViewWrap.appendChild(rangeBar);

      function setSplit(val) {
        const clamped = Math.min(100, Math.max(0, Math.round(val)));
        state.sections[id].split = clamped;
        stage.style.setProperty('--split', clamped + '%');
        handle.setAttribute('aria-valuenow', String(clamped));
        rangeInput.value = String(clamped);
        splitReadout.textContent = 'Suwak: ' + clamped + '%';
      }

      let dragging = false;
      function updateFromPointer(clientX) {
        const rect = stage.getBoundingClientRect();
        if (!rect.width) return;
        const pct = ((clientX - rect.left) / rect.width) * 100;
        setSplit(pct);
      }

      stage.addEventListener('pointerdown', function (e) {
        dragging = true;
        if (stage.setPointerCapture) {
          try { stage.setPointerCapture(e.pointerId); } catch (_) {}
        }
        updateFromPointer(e.clientX);
      });
      stage.addEventListener('pointermove', function (e) {
        if (!dragging) return;
        updateFromPointer(e.clientX);
      });
      stage.addEventListener('pointerup', function () { dragging = false; });
      stage.addEventListener('pointercancel', function () { dragging = false; });

      handle.addEventListener('keydown', function (e) {
        const step = e.shiftKey ? 10 : 2;
        if (e.key === 'ArrowLeft') {
          e.preventDefault();
          setSplit(state.sections[id].split - step);
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          setSplit(state.sections[id].split + step);
        } else if (e.key === 'Home') {
          e.preventDefault();
          setSplit(0);
        } else if (e.key === 'End') {
          e.preventDefault();
          setSplit(100);
        }
      });

      rangeInput.addEventListener('input', function () {
        setSplit(Number(rangeInput.value));
      });

      btnBefore.addEventListener('click', function () { setSplit(100); });
      btnMid.addEventListener('click', function () { setSplit(50); });
      btnAfter.addEventListener('click', function () { setSplit(0); });

      // Side-by-side containers
      const fBefore = el('div', 'sbs-frame');
      fBefore.appendChild(el('div', 'sbs-cap', beforeLabelText));
      const sbsImgBefore = document.createElement('img');
      sbsImgBefore.className = 'ba-img';
      sbsImgBefore.src = sec.before_url;
      sbsImgBefore.alt = beforeLabelText;
      fBefore.appendChild(sbsImgBefore);

      const fAfter = el('div', 'sbs-frame');
      fAfter.appendChild(el('div', 'sbs-cap after', afterLabelText));
      const sbsImgAfter = document.createElement('img');
      sbsImgAfter.className = 'ba-img';
      sbsImgAfter.src = sec.after_url;
      sbsImgAfter.alt = afterLabelText;
      fAfter.appendChild(sbsImgAfter);

      sideBySideWrap.appendChild(fBefore);
      sideBySideWrap.appendChild(fAfter);

      let sideMode = false;
      btnToggleMode.addEventListener('click', function () {
        sideMode = !sideMode;
        sliderViewWrap.classList.toggle('hidden', sideMode);
        sideBySideWrap.classList.toggle('hidden', !sideMode);
        btnToggleMode.textContent = sideMode ? 'Tryb suwaka' : 'Widok obok siebie';
      });
    } else {
      const missingBox = el(
        'div',
        'missing-img-box',
        'Brak pliku obrazka Before lub After dla tej sekcji (before=' +
          (sec.before_image || 'brak') + ', after=' + (sec.after_image || 'brak') + ').'
      );
      sliderViewWrap.appendChild(missingBox);
    }

    body.appendChild(sliderViewWrap);
    body.appendChild(sideBySideWrap);

    const notesWrap = el('div', 'card-notes-wrap');
    notesWrap.appendChild(el('label', 'field-label', 'Uwagi / poprawki do tej sekcji'));
    const notesInput = document.createElement('textarea');
    notesInput.className = 'notes-input';
    notesInput.rows = 2;
    notesInput.value = state.sections[id].notes;
    notesInput.placeholder = 'Wpisz uwagi dotyczące wyglądu lub układu tej sekcji (opcjonalnie)...';
    notesInput.addEventListener('input', function () {
      state.sections[id].notes = notesInput.value;
      updateLiveStats();
    });
    notesWrap.appendChild(notesInput);
    body.appendChild(notesWrap);

    card.appendChild(body);
    return card;
  }

  function renderExtraCard(ex) {
    const id = ex.id;
    const editable = Boolean(ex.editable);
    const orig = String(ex.content || '');
    state.extraCards[id] = {
      id: id,
      title: ex.title || id,
      editable: editable,
      original: orig,
      edited: orig,
      ok: Boolean(ex.ok),
      notes: String(ex.notes || '')
    };

    const card = el('article', 'review-card');
    if (state.extraCards[id].ok) card.classList.add('is-ok');

    const header = el('div', 'card-header');
    const tg = el('div', 'card-title-group');
    const tr = el('div', 'card-title-row');
    tr.appendChild(el('h3', '', ex.title || id));
    if (ex.kind) tr.appendChild(el('span', 'pill pill-muted', String(ex.kind).toUpperCase()));
    tg.appendChild(tr);
    if (ex.description) tg.appendChild(el('div', 'card-desc', ex.description));

    const controls = el('div', 'card-controls');
    const okToggle = buildOkToggle(state.extraCards[id].ok, function (checked) {
      state.extraCards[id].ok = checked;
      card.classList.toggle('is-ok', checked);
      updateLiveStats();
    });
    controls.appendChild(okToggle.node);
    header.appendChild(tg);
    header.appendChild(controls);
    card.appendChild(header);

    const body = el('div', 'card-body');
    if (editable) {
      const ta = document.createElement('textarea');
      ta.className = 'channel-textarea';
      ta.value = orig;
      ta.addEventListener('input', function () {
        state.extraCards[id].edited = ta.value;
        updateLiveStats();
      });
      body.appendChild(ta);
    } else if (orig) {
      const md = el('div', 'md-preview');
      md.innerHTML = renderMarkdownHtml(orig);
      body.appendChild(md);
    }

    if (Array.isArray(ex.items) && ex.items.length) {
      const list = el('div', 'checklist-items');
      ex.items.forEach(function (it) {
        list.appendChild(el('div', 'checklist-item', '- ' + String(it)));
      });
      body.appendChild(list);
    }

    if (Array.isArray(ex.links) && ex.links.length) {
      const links = el('div', 'extra-links');
      ex.links.forEach(function (lnk) {
        const a = el('a', 'btn btn-sm btn-ghost', lnk.label || lnk.url);
        a.href = lnk.url || '#';
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        links.appendChild(a);
      });
      body.appendChild(links);
    }

    if (ex.image_url) {
      const img = document.createElement('img');
      img.className = 'ba-img';
      img.src = ex.image_url;
      img.alt = ex.title || id;
      body.appendChild(img);
    }

    const notesWrap = el('div', 'card-notes-wrap');
    notesWrap.appendChild(el('label', 'field-label', 'Uwagi do tej karty'));
    const notesInput = document.createElement('textarea');
    notesInput.className = 'notes-input';
    notesInput.rows = 2;
    notesInput.value = state.extraCards[id].notes;
    notesInput.addEventListener('input', function () {
      state.extraCards[id].notes = notesInput.value;
      updateLiveStats();
    });
    notesWrap.appendChild(notesInput);
    body.appendChild(notesWrap);

    card.appendChild(body);
    return card;
  }

  function collectSubmission(action) {
    const channelsOut = {};
    Object.keys(state.channels).forEach(function (id) {
      const ch = state.channels[id];
      channelsOut[id] = {
        ok: ch.ok,
        edited_content: ch.edited,
        notes: ch.notes
      };
    });

    const sectionsOut = {};
    Object.keys(state.sections).forEach(function (id) {
      const sec = state.sections[id];
      sectionsOut[id] = {
        ok: sec.ok,
        notes: sec.notes
      };
    });

    const extraOut = {};
    Object.keys(state.extraCards).forEach(function (id) {
      const ex = state.extraCards[id];
      extraOut[id] = {
        ok: ex.ok,
        edited_content: ex.edited,
        notes: ex.notes
      };
    });

    return {
      action: action,
      general_notes: document.getElementById('generalNotesInput').value || '',
      channels: channelsOut,
      sections: sectionsOut,
      extra_cards: extraOut
    };
  }

  function showDoneScreen(result) {
    state.submitted = true;
    document.getElementById('confirmModal').classList.add('hidden');
    document.getElementById('mainContent').classList.add('hidden');
    document.getElementById('doneScreen').classList.remove('hidden');

    const card = document.querySelector('#doneScreen .done-card');
    const heading = document.getElementById('doneHeading');
    const lead = document.getElementById('doneLead');
    const icon = document.getElementById('doneIcon');
    const meta = document.getElementById('doneMeta');

    const decision = result.decision || {};
    const action = decision.action;
    if (action === 'request_changes') {
      card.classList.add('is-revision');
      heading.textContent = 'Wysłano uwagi do poprawy';
      lead.textContent = 'Publikacja została wstrzymana. Agent otrzymał Twoje uwagi i ręczne sugestie (kod wyjścia: 2).';
      icon.innerHTML =
        '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">' +
        '<path stroke-linecap="round" stroke-linejoin="round" d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" /></svg>';
    } else if (action === 'save_edits_and_approve') {
      card.classList.remove('is-revision');
      heading.textContent = 'Zapisano ręczne poprawki i zatwierdzono wydanie';
      lead.textContent = 'Agent otrzymał Twoje zedytowane treści i może przejść do publikacji (kod wyjścia: 0).';
      icon.innerHTML =
        '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3">' +
        '<path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7" /></svg>';
    } else {
      card.classList.remove('is-revision');
      heading.textContent = 'Szybkie zatwierdzenie całości zapisane';
      lead.textContent = 'Wszystkie treści zostały zatwierdzone bez zmian. Agent może przejść do publikacji (kod wyjścia: 0).';
      icon.innerHTML =
        '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3">' +
        '<path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7" /></svg>';
    }

    const summary = decision.summary || {};
    meta.textContent = [
      'Wersja: v' + (decision.version || '?'),
      'Akcja: ' + action,
      'Zatwierdzono: ' + String(Boolean(decision.approved)),
      'Użyj ręcznych edycji: ' + String(Boolean(decision.use_edited_texts)),
      'Kanały OK: ' + (summary.channels_ok ?? 0) + '/' + (summary.channels_total ?? 0),
      'Zmodyfikowane kanały: ' + (summary.channels_modified ?? 0),
      'Sekcje OK: ' + (summary.sections_ok ?? 0) + '/' + (summary.sections_total ?? 0),
      'Plik decyzji: ' + (result.output_path || '')
    ].join('\n');
  }

  function submitDecision(action) {
    if (state.submitting || state.submitted) return;
    state.submitting = true;
    const errBanner = document.getElementById('submitErrorBanner');
    errBanner.classList.add('hidden');

    ['btnFastApprove', 'btnSaveEditsApprove', 'btnRequestChanges'].forEach(function (bid) {
      document.getElementById(bid).disabled = true;
    });

    const payload = collectSubmission(action);
    fetch('/api/decision', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
      .then(function (resp) {
        return resp.json().then(function (data) {
          return { ok: resp.ok, data: data };
        });
      })
      .then(function (res) {
        if (!res.ok || !res.data.ok) {
          throw new Error((res.data && res.data.error) || 'Błąd zapisu decyzji');
        }
        showDoneScreen(res.data);
      })
      .catch(function (err) {
        state.submitting = false;
        ['btnFastApprove', 'btnSaveEditsApprove', 'btnRequestChanges'].forEach(function (bid) {
          document.getElementById(bid).disabled = false;
        });
        errBanner.textContent = 'Nie udało się wysłać decyzji: ' + err.message;
        errBanner.classList.remove('hidden');
      });
  }

  function hasManualEdits() {
    const chEdited = Object.keys(state.channels).some(function (id) {
      return state.channels[id].edited !== state.channels[id].original;
    });
    const exEdited = Object.keys(state.extraCards).some(function (id) {
      return state.extraCards[id].editable && state.extraCards[id].edited !== state.extraCards[id].original;
    });
    return chEdited || exEdited;
  }

  function renderDashboard(data) {
    state.review = data;
    document.getElementById('dashTitle').textContent = data.title || 'Panel przedwydaniowy BadWords';
    document.getElementById('versionBadge').textContent = 'v' + (data.version || '0.0.0');
    document.getElementById('dateBadge').textContent = data.release_date || '';

    const previewPath = data.preview_path || '/preview/';
    const fullPreviewLink = document.getElementById('fullPreviewLink');
    fullPreviewLink.href = previewPath;
    document.getElementById('previewUrlHint').textContent = window.location.origin + previewPath;

    if (data.summary) {
      document.getElementById('agentSummaryBox').classList.remove('hidden');
      document.getElementById('agentSummaryText').textContent = data.summary;
    }

    const channels = Array.isArray(data.channels) ? data.channels : [];
    const channelsWrap = document.getElementById('channelsContainer');
    channelsWrap.innerHTML = '';
    document.getElementById('navChannelsCount').textContent = String(channels.length);
    if (!channels.length) {
      channelsWrap.appendChild(el('div', 'empty-card', 'Brak zdefiniowanych kanałów release notes.'));
    } else {
      channels.forEach(function (ch) {
        channelsWrap.appendChild(renderChannelCard(ch));
      });
    }

    const sections = Array.isArray(data.sections) ? data.sections : [];
    const sectionsWrap = document.getElementById('sectionsContainer');
    sectionsWrap.innerHTML = '';
    document.getElementById('navSectionsCount').textContent = String(sections.length);
    if (!sections.length) {
      sectionsWrap.appendChild(
        el(
          'div',
          'empty-card',
          'Brak dołączonych wycinków Przed / Po dla tego wydania. Pełną stronę możesz obejrzeć przez przycisk "Podgląd całej strony WWW" na górze.'
        )
      );
    } else {
      sections.forEach(function (sec) {
        sectionsWrap.appendChild(renderSectionDiffCard(sec));
      });
    }

    const extras = Array.isArray(data.extra_cards) ? data.extra_cards : [];
    if (extras.length) {
      document.getElementById('extraCardsSection').classList.remove('hidden');
      document.getElementById('navExtraLink').classList.remove('hidden');
      document.getElementById('navExtraCount').textContent = String(extras.length);
      const extraWrap = document.getElementById('extraCardsContainer');
      extraWrap.innerHTML = '';
      extras.forEach(function (ex) {
        extraWrap.appendChild(renderExtraCard(ex));
      });
    }

    document.getElementById('generalNotesInput').addEventListener('input', updateLiveStats);

    document.getElementById('markAllChannelsOkBtn').addEventListener('click', function () {
      Object.keys(state.channels).forEach(function (id) {
        state.channels[id].ok = true;
        if (state.channels[id]._setOk) state.channels[id]._setOk(true);
        if (state.channels[id]._card) state.channels[id]._card.classList.add('is-ok');
      });
      updateLiveStats();
    });

    document.getElementById('markAllSectionsOkBtn').addEventListener('click', function () {
      Object.keys(state.sections).forEach(function (id) {
        state.sections[id].ok = true;
        if (state.sections[id]._setOk) state.sections[id]._setOk(true);
        if (state.sections[id]._card) state.sections[id]._card.classList.add('is-ok');
      });
      updateLiveStats();
    });

    document.getElementById('btnFastApprove').addEventListener('click', function () {
      if (hasManualEdits()) {
        document.getElementById('confirmModal').classList.remove('hidden');
      } else {
        submitDecision('fast_approve');
      }
    });

    document.getElementById('btnSaveEditsApprove').addEventListener('click', function () {
      submitDecision('save_edits_and_approve');
    });

    document.getElementById('btnRequestChanges').addEventListener('click', function () {
      submitDecision('request_changes');
    });

    document.getElementById('modalUseSaveApprove').addEventListener('click', function () {
      document.getElementById('confirmModal').classList.add('hidden');
      submitDecision('save_edits_and_approve');
    });

    document.getElementById('modalForceFastApprove').addEventListener('click', function () {
      document.getElementById('confirmModal').classList.add('hidden');
      submitDecision('fast_approve');
    });

    document.getElementById('modalCancel').addEventListener('click', function () {
      document.getElementById('confirmModal').classList.add('hidden');
    });

    updateLiveStats();
  }

  fetch('/api/state')
    .then(function (resp) {
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      return resp.json();
    })
    .then(renderDashboard)
    .catch(function (err) {
      const box = document.getElementById('submitErrorBanner');
      box.textContent = 'Nie udało się załadować danych panelu: ' + err.message;
      box.classList.remove('hidden');
    });
})();
