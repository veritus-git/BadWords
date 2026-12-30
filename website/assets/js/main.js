(function () {
  'use strict';

  // 0. Lightweight OS Detection (for subtle recommendation on /download & hero button)
  const detectUserOS = function () {
    try {
      const ua = ((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || navigator.userAgent || '').toLowerCase();
      if (ua.indexOf('win') !== -1) return 'windows';
      if (ua.indexOf('mac') !== -1) return 'mac';
      if (ua.indexOf('linux') !== -1 || ua.indexOf('x11') !== -1) return 'linux';
    } catch (_) {}
    return null;
  };

  try {
    const os = detectUserOS();
    const osCards = document.querySelectorAll('[data-os-card]');
    if (osCards.length) {
      const targetOS = os || 'windows';
      osCards.forEach(function (card) {
        const isMatch = card.getAttribute('data-os-card') === targetOS;
        card.classList.toggle('is-recommended', isMatch && Boolean(os));
        const cta = card.querySelector('.os-card-cta');
        if (cta) {
          cta.classList.toggle('btn-primary', isMatch);
          cta.classList.toggle('btn-surface', !isMatch);
        }
      });
    }

    const heroCta = document.getElementById('heroDownloadBtn');
    const heroCtaLabel = document.getElementById('heroDownloadLabel');
    if (heroCta && heroCtaLabel && os) {
      const osMap = {
        windows: { href: '/download/windows', label: 'Download for Windows' },
        mac: { href: '/download/mac', label: 'Download for macOS' },
        linux: { href: '/download/linux', label: 'Download for Linux' }
      };
      if (osMap[os]) {
        heroCta.setAttribute('href', osMap[os].href);
        heroCtaLabel.textContent = osMap[os].label;
      }
    }
  } catch (err) {
    console.error('OS hint init error:', err);
  }

  // 0b. Crisp Resting + Subtle 3D Cursor Tilt on ALL Screenshot Stages (sharp text at rest, tilts on hover)
  try {
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const finePointer = window.matchMedia('(pointer: fine)');
    document.querySelectorAll('.tilt-stage').forEach(function (stage) {
      const shot = stage.querySelector('.tilt-shot');
      let frame = 0;
      let settleTimer = 0;
      let tx = 0;
      let ty = 0;

      const paintTilt = function () {
        stage.style.setProperty('--tilt-x', tx.toFixed(2) + 'deg');
        stage.style.setProperty('--tilt-y', ty.toFixed(2) + 'deg');
        frame = 0;
      };

      stage.addEventListener('pointermove', function (e) {
        if (motion.matches || !finePointer.matches || window.innerWidth <= 760) return;
        if (settleTimer) { clearTimeout(settleTimer); settleTimer = 0; }
        const box = stage.getBoundingClientRect();
        if (!box.width || !box.height) return;
        const maxX = stage.classList.contains('hero-showcase') ? 2.2 : 3.2;
        const maxY = stage.classList.contains('hero-showcase') ? 2.8 : 4.0;
        tx = -(e.clientY - box.top - box.height / 2) / box.height * maxX;
        ty = (e.clientX - box.left - box.width / 2) / box.width * maxY;
        stage.classList.add('is-tilting', 'is-moving');
        if (!frame) frame = requestAnimationFrame(paintTilt);
      }, { passive: true });

      stage.addEventListener('pointerleave', function () {
        tx = 0;
        ty = 0;
        stage.classList.remove('is-moving');
        if (!frame) frame = requestAnimationFrame(paintTilt);
        settleTimer = setTimeout(function () {
          stage.classList.remove('is-tilting');
          if (shot) shot.style.willChange = 'auto';
        }, 520);
      }, { passive: true });
    });
  } catch (err) {
    console.error('Tilt stage init error:', err);
  }

  // 1. Mobile Navigation Toggle
  try {
    const btn = document.getElementById('mobileMenuBtn');
    const panel = document.getElementById('mobileMenuPanel');
    const iconOpen = document.getElementById('menuIconOpen');
    const iconClose = document.getElementById('menuIconClose');

    if (btn && panel) {
      const setOpen = function (open) {
        panel.classList.toggle('hidden', !open);
        if (iconOpen) iconOpen.classList.toggle('hidden', open);
        if (iconClose) iconClose.classList.toggle('hidden', !open);
        btn.setAttribute('aria-expanded', String(open));
      };

      btn.addEventListener('click', function () {
        setOpen(panel.classList.contains('hidden'));
      });

      document.querySelectorAll('.mobile-link').forEach(function (el) {
        el.addEventListener('click', function () { setOpen(false); });
      });
    }
  } catch (err) {
    console.error('Mobile nav init error:', err);
  }

  // 2. Smooth 4-Stage Animated Workflow Showcase (Import -> Analyze -> Edit -> Export)
  try {
    const wfDemo = document.getElementById('wfDemo');
    if (wfDemo) {
      const stepBtns = Array.prototype.slice.call(wfDemo.querySelectorAll('.wf-step'));
      const scenes = Array.prototype.slice.call(wfDemo.querySelectorAll('.wf-scene'));
      const captionEl = document.getElementById('wfCaption');
      const footerLinkEl = document.getElementById('wfFooterLink');
      const playToggle = document.getElementById('wfPlayToggle');
      const iconPause = document.getElementById('wfIconPause');
      const iconPlay = document.getElementById('wfIconPlay');
      const playLabel = document.getElementById('wfPlayLabel');
      const analyzeBarsEl = document.getElementById('wfAnalyzeBars');
      const scanBeamEl = wfDemo.querySelector('.wf-scan-beam');
      const threshDbEl = document.getElementById('wfThreshDb');
      const durAfterEl = document.getElementById('wfDurAfter');
      const savedTagEl = document.getElementById('wfSavedTag');

      const STAGE_DURATION_MS = 5200;
      const STAGES = [
        {
          caption: 'Connect straight to your open DaVinci Resolve timeline (Free or Studio), or drop local video and audio files in Standalone Mode.',
          linkText: 'See DaVinci Resolve guide ->',
          linkHref: '/davinci-resolve'
        },
        {
          caption: 'BadWords transcribes speech locally on CUDA, Vulkan, MLX, or CPU - flagging stutters, retakes, filler words, and dead air verbatim.',
          linkText: 'Explore AI & transcription ->',
          linkHref: '/features#verbatim'
        },
        {
          caption: 'Cross out bad takes in text or dial in the live silence threshold. Dead gaps collapse instantly into a tight rough cut.',
          linkText: 'Inspect waveform & editing ->',
          linkHref: '/features#silence'
        },
        {
          caption: 'Assemble a fresh, non-destructive DaVinci Resolve timeline with color markers, or export XML, FCPXML, OTIO, and EDL for any editor.',
          linkText: 'Browse all features ->',
          linkHref: '/features#assembly'
        }
      ];

      // Build 180 fine, realistic studio-style waveform spikes for Stage 02 (Analyze)
      const BAR_COUNT = 180;
      const barEls = [];
      if (analyzeBarsEl) {
        analyzeBarsEl.innerHTML = '';
        for (let i = 0; i < BAR_COUNT; i++) {
          const t = i / (BAR_COUNT - 1);
          let kind = 'k-clean';
          let env = 0;
          if (t < 0.18) {
            kind = 'k-blue';
            env = 0.25 + 0.72 * Math.abs(Math.sin(i * 0.43 + 0.4)) * (0.45 + 0.55 * Math.abs(Math.cos(i * 0.17)));
          } else if (t < 0.225) {
            kind = 'k-red';
            env = 0.35 + 0.60 * Math.abs(Math.sin(i * 0.72));
          } else if (t < 0.295) {
            kind = 'k-blue';
            env = 0.22 + 0.68 * Math.abs(Math.sin(i * 0.51 + 1.1)) * (0.5 + 0.5 * Math.sin(i * 0.23 + 0.7));
          } else if (t < 0.39) {
            kind = 'k-sil';
            env = 0;
          } else if (t < 0.555) {
            kind = 'k-red';
            env = 0.20 + 0.78 * Math.abs(Math.sin(i * 0.47 + 0.2)) * (0.4 + 0.6 * Math.abs(Math.cos(i * 0.19)));
          } else if (t < 0.635) {
            kind = 'k-sil';
            env = 0;
          } else {
            kind = 'k-clean';
            const fadeOut = t > 0.94 ? (1 - t) / 0.06 : 1;
            env = (0.24 + 0.76 * Math.abs(Math.sin(i * 0.41 + 0.9)) * (0.38 + 0.62 * Math.abs(Math.cos(i * 0.16)))) * fadeOut;
          }
          // Add crisp speech micro-syllable dips inside non-silent regions
          if (kind !== 'k-sil' && ((i % 13 === 0) || (i % 19 === 0))) {
            env *= 0.24;
          }
          const hPct = kind === 'k-sil' ? 3 : Math.max(8, Math.min(98, Math.round(env * 96)));
          const b = document.createElement('span');
          b.className = 'wf-wbar ' + kind;
          b.style.setProperty('--bar-h', hPct + '%');
          analyzeBarsEl.appendChild(b);
          barEls.push(b);
        }
      }

      const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      let activeIdx = 0;
      let elapsedMs = 0;
      let paused = reduceMotion;
      let inView = true;
      let lastTs = 0;
      let rafId = 0;

      const formatMmSs = function (totalSec) {
        const s = Math.max(0, Math.round(totalSec));
        const m = Math.floor(s / 60);
        const r = s % 60;
        return String(m).padStart(2, '0') + ':' + String(r).padStart(2, '0');
      };

      const updatePlayUi = function () {
        if (iconPause) iconPause.classList.toggle('hidden', paused);
        if (iconPlay) iconPlay.classList.toggle('hidden', !paused);
        if (playLabel) playLabel.textContent = paused ? 'Play' : 'Pause';
        if (playToggle) {
          playToggle.setAttribute('aria-pressed', String(paused));
          playToggle.setAttribute('aria-label', paused ? 'Resume workflow animation' : 'Pause workflow animation');
        }
      };

      const updateStageDynamicVisuals = function (idx, frac) {
        // Stage 02 (Analyze): sweep scan beam & colorize passed bars
        if (idx === 1) {
          const scanFrac = reduceMotion ? 1 : Math.min(1, Math.max(0, (frac - 0.04) / 0.72));
          if (scanBeamEl) {
            scanBeamEl.style.left = (scanFrac * 100).toFixed(2) + '%';
            scanBeamEl.style.opacity = scanFrac > 0.99 ? '0' : '1';
          }
          const cutoff = Math.floor(scanFrac * barEls.length);
          for (let i = 0; i < barEls.length; i++) {
            barEls[i].classList.toggle('is-scanned', i < cutoff);
          }
        }

        // Stage 03 (Edit): threshold readout + magnetic ripple collapse + duration countdown
        if (idx === 2) {
          const editScene = scenes[2];
          const sliderFrac = reduceMotion ? 1 : Math.min(1, Math.max(0, (frac - 0.08) / 0.28));
          const dbVal = Math.round(-52 + sliderFrac * 10);
          if (threshDbEl) threshDbEl.textContent = String(dbVal) + ' dB';

          const collapsed = reduceMotion || frac >= 0.40;
          if (editScene) editScene.classList.toggle('is-collapsed', collapsed);

          const countFrac = reduceMotion ? 1 : Math.min(1, Math.max(0, (frac - 0.40) / 0.24));
          const eased = 1 - Math.pow(1 - countFrac, 3);
          const curSec = 1120 - eased * (1120 - 665); // 18:40 -> 11:05
          if (durAfterEl) durAfterEl.textContent = formatMmSs(curSec);
          if (savedTagEl) savedTagEl.textContent = '-' + Math.round(eased * 41) + '% cut';
        }
      };

      const activateStage = function (idx, initialFrac) {
        activeIdx = ((idx % STAGES.length) + STAGES.length) % STAGES.length;
        const frac = typeof initialFrac === 'number' ? Math.max(0, Math.min(1, initialFrac)) : 0;
        elapsedMs = frac * STAGE_DURATION_MS;
        wfDemo.setAttribute('data-stage', String(activeIdx));

        stepBtns.forEach(function (btn, i) {
          const isAct = i === activeIdx;
          btn.classList.toggle('is-active', isAct);
          btn.setAttribute('aria-selected', String(isAct));
          btn.style.setProperty('--wf-progress', isAct ? (frac * 100).toFixed(2) + '%' : '0%');
        });

        scenes.forEach(function (sc, i) {
          sc.classList.remove('is-collapsed');
          if (i === activeIdx) {
            // Restart scene CSS choreography cleanly on step switch
            sc.classList.remove('is-active');
            void sc.offsetWidth;
            sc.classList.add('is-active');
          } else {
            sc.classList.remove('is-active');
          }
        });

        const meta = STAGES[activeIdx];
        if (captionEl && meta) captionEl.textContent = meta.caption;
        if (footerLinkEl && meta) {
          footerLinkEl.textContent = meta.linkText;
          footerLinkEl.setAttribute('href', meta.linkHref);
        }

        updateStageDynamicVisuals(activeIdx, frac);
      };

      const tick = function (now) {
        if (!lastTs) lastTs = now;
        const dt = Math.min(80, Math.max(0, now - lastTs));
        lastTs = now;

        if (!paused && inView && !document.hidden) {
          elapsedMs += dt;
          if (elapsedMs >= STAGE_DURATION_MS) {
            activateStage(activeIdx + 1, 0);
          } else {
            const frac = elapsedMs / STAGE_DURATION_MS;
            if (stepBtns[activeIdx]) {
              stepBtns[activeIdx].style.setProperty('--wf-progress', (frac * 100).toFixed(2) + '%');
            }
            updateStageDynamicVisuals(activeIdx, frac);
          }
        }
        rafId = requestAnimationFrame(tick);
      };

      stepBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          const target = Number(btn.getAttribute('data-wf-step') || '0');
          activateStage(target, 0);
        });
      });

      if (playToggle) {
        playToggle.addEventListener('click', function () {
          paused = !paused;
          lastTs = 0;
          updatePlayUi();
        });
      }

      if ('IntersectionObserver' in window) {
        const obs = new IntersectionObserver(function (entries) {
          entries.forEach(function (entry) {
            inView = entry.isIntersecting;
            if (inView) lastTs = 0;
          });
        }, { threshold: 0.15 });
        obs.observe(wfDemo);
      }

      // Deterministic hook for automated visual inspection of each stage
      window.__bwSetWorkflowStage = function (idx, frac) {
        paused = true;
        updatePlayUi();
        activateStage(Number(idx) || 0, typeof frac === 'number' ? frac : 0.72);
      };

      updatePlayUi();
      activateStage(0, reduceMotion ? 0.75 : 0);
      if (!rafId) rafId = requestAnimationFrame(tick);
    }
  } catch (err) {
    console.error('Workflow showcase error:', err);
  }

  // 3. Clipboard Copy Button on Download Pages
  try {
    const osCommand = document.getElementById('osCommand');
    const copyBtn = document.getElementById('copyCommandBtn');
    if (copyBtn && osCommand) {
      let resetTimer = null;
      copyBtn.addEventListener('click', async function () {
        const text = osCommand.textContent.trim();
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
          } else {
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            document.body.removeChild(ta);
          }
          copyBtn.textContent = 'Copied!';
          copyBtn.classList.add('is-copied');
          if (resetTimer) clearTimeout(resetTimer);
          resetTimer = setTimeout(function () {
            copyBtn.textContent = 'Copy';
            copyBtn.classList.remove('is-copied');
          }, 2000);
        } catch (err) {
          console.error('Copy failed:', err);
        }
      });
    }
  } catch (err) {
    console.error('Copy button error:', err);
  }

  // 4. Fullscreen Lightbox Modal
  try {
    const modal = document.getElementById('lightboxModal');
    const modalImg = document.getElementById('lightboxImg');
    const modalCaption = document.getElementById('lightboxCaption');
    const closeBtn = document.getElementById('lightboxCloseBtn');
    let lastTrigger = null;

    if (modal && modalImg && modalCaption) {
      const openModal = function (src, caption, triggerEl) {
        lastTrigger = triggerEl || null;
        modalImg.src = src;
        modalImg.alt = caption || 'BadWords screenshot preview';
        modalCaption.textContent = caption || '';
        modal.classList.add('is-open');
        document.body.style.overflow = 'hidden';
        if (closeBtn) closeBtn.focus();
      };

      const closeModal = function () {
        modal.classList.remove('is-open');
        modalImg.src = '';
        document.body.style.overflow = '';
        if (lastTrigger && typeof lastTrigger.focus === 'function') {
          lastTrigger.focus();
        }
      };

      document.querySelectorAll('.lightbox-trigger').forEach(function (trigger) {
        trigger.addEventListener('click', function () {
          const src = trigger.getAttribute('data-lightbox-src');
          const caption = trigger.getAttribute('data-lightbox-caption') || '';
          if (src) openModal(src, caption, trigger);
        });
      });

      if (closeBtn) closeBtn.addEventListener('click', closeModal);
      modal.addEventListener('click', function (e) {
        if (e.target === modal) closeModal();
      });
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && modal.classList.contains('is-open')) {
          closeModal();
        }
      });
    }
  } catch (err) {
    console.error('Lightbox error:', err);
  }

  // 5. Changelog Version Group Filter
  try {
    const filterBtns = document.querySelectorAll('[data-changelog-filter]');
    const releaseCards = document.querySelectorAll('[data-release-major]');
    if (filterBtns.length && releaseCards.length) {
      filterBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          const val = btn.getAttribute('data-changelog-filter');
          filterBtns.forEach(function (b) { b.classList.toggle('is-active', b === btn); });
          releaseCards.forEach(function (card) {
            const maj = card.getAttribute('data-release-major');
            const show = val === 'all' || val === maj || (val === 'older' && (maj === '2' || maj === '1'));
            card.classList.toggle('hidden', !show);
          });
        });
      });
    }
  } catch (err) {
    console.error('Changelog filter error:', err);
  }

  // 6. Docs Search (Granular Subheading/Item Indexing, Ranked Cards & Term Highlighting)
  try {
    const searchInput = document.getElementById('docsSearchInput');
    const clearBtn = document.getElementById('docsSearchClear');
    const metaEl = document.getElementById('docsSearchMeta');
    const emptyState = document.getElementById('docsEmptyState');
    const resultsBox = document.getElementById('docsSearchResults');
    const docsArticle = document.querySelector('.docs-article');
    const sections = document.querySelectorAll('.docs-article section');
    const navLinks = document.querySelectorAll('.docs-nav a');

    if (searchInput && sections.length && docsArticle) {
      const escapeReg = function (s) {
        return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      };

      // Build granular search index across h2, h3, h4, p, li, callouts, and table rows
      const searchEntries = [];
      sections.forEach(function (sec) {
        const secId = sec.getAttribute('id') || '';
        const h2 = sec.querySelector('h2');
        const secTitle = h2 ? h2.textContent.trim() : secId;
        const secKeywords = (sec.getAttribute('data-keywords') || '').trim();
        let currentSub = '';
        let currentAnchorEl = h2 || sec;

        const nodes = sec.querySelectorAll('h3, h4, p, li, .docs-callout, tbody tr');
        nodes.forEach(function (node) {
          if (node.tagName === 'H3' || node.tagName === 'H4') {
            currentSub = node.textContent.trim();
            currentAnchorEl = node;
            searchEntries.push({
              sec: sec,
              secId: secId,
              secTitle: secTitle,
              subTitle: currentSub,
              el: node,
              kind: 'heading',
              text: currentSub,
              hay: (currentSub + ' ' + secTitle + ' ' + secKeywords).toLowerCase()
            });
            return;
          }
          // Skip paragraphs directly inside .docs-callout or li to avoid duplicate entries
          if (node.tagName === 'P' && node.closest('li, .docs-callout')) return;
          const txt = node.textContent.replace(/\s+/g, ' ').trim();
          if (!txt || txt.length < 4) return;
          const isCodeOrRow = node.tagName === 'TR' || Boolean(node.querySelector('code, .kbd, strong'));
          searchEntries.push({
            sec: sec,
            secId: secId,
            secTitle: secTitle,
            subTitle: currentSub,
            el: node,
            kind: node.tagName === 'TR' ? 'row' : (isCodeOrRow ? 'detail' : 'body'),
            text: txt,
            hay: (txt + ' ' + currentSub + ' ' + secTitle).toLowerCase()
          });
        });
      });

      const clearHighlights = function () {
        docsArticle.querySelectorAll('mark.docs-hit').forEach(function (mk) {
          const parent = mk.parentNode;
          if (!parent) return;
          parent.replaceChild(document.createTextNode(mk.textContent), mk);
          parent.normalize();
        });
      };

      const applyInlineHighlights = function (tokens) {
        if (!tokens.length) return;
        const rx = new RegExp('(' + tokens.map(escapeReg).join('|') + ')', 'gi');
        const walker = document.createTreeWalker(docsArticle, NodeFilter.SHOW_TEXT, {
          acceptNode: function (node) {
            if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
            const p = node.parentElement;
            if (!p) return NodeFilter.FILTER_REJECT;
            if (p.closest('#docsSearchResults, #docsEmptyState, script, style, mark')) return NodeFilter.FILTER_REJECT;
            if (p.closest('section.hidden')) return NodeFilter.FILTER_REJECT;
            return NodeFilter.FILTER_ACCEPT;
          }
        });
        const textNodes = [];
        let cur;
        while ((cur = walker.nextNode())) textNodes.push(cur);
        textNodes.forEach(function (tn) {
          const val = tn.nodeValue;
          rx.lastIndex = 0;
          if (!rx.test(val)) return;
          rx.lastIndex = 0;
          const frag = document.createDocumentFragment();
          let lastIdx = 0;
          let m;
          while ((m = rx.exec(val)) !== null) {
            if (m.index > lastIdx) {
              frag.appendChild(document.createTextNode(val.slice(lastIdx, m.index)));
            }
            const mk = document.createElement('mark');
            mk.className = 'docs-hit';
            mk.textContent = m[0];
            frag.appendChild(mk);
            lastIdx = m.index + m[0].length;
          }
          if (lastIdx < val.length) {
            frag.appendChild(document.createTextNode(val.slice(lastIdx)));
          }
          tn.parentNode.replaceChild(frag, tn);
        });
      };

      const renderSnippetWithMarks = function (container, rawText, tokens) {
        const clean = rawText.length > 210 ? rawText.slice(0, 207) + '...' : rawText;
        if (!tokens.length) {
          container.textContent = clean;
          return;
        }
        const rx = new RegExp('(' + tokens.map(escapeReg).join('|') + ')', 'gi');
        let last = 0;
        let m;
        while ((m = rx.exec(clean)) !== null) {
          if (m.index > last) {
            container.appendChild(document.createTextNode(clean.slice(last, m.index)));
          }
          const mk = document.createElement('mark');
          mk.className = 'docs-hit';
          mk.textContent = m[0];
          container.appendChild(mk);
          last = m.index + m[0].length;
        }
        if (last < clean.length) {
          container.appendChild(document.createTextNode(clean.slice(last)));
        }
      };

      let pulseEl = null;
      const applyFilter = function () {
        clearHighlights();
        const rawQ = searchInput.value.trim();
        const q = rawQ.toLowerCase();
        const tokens = q.split(/\s+/).filter(Boolean);
        if (clearBtn) clearBtn.classList.toggle('hidden', !q);

        if (!tokens.length) {
          sections.forEach(function (sec) {
            sec.classList.remove('hidden');
            const id = sec.getAttribute('id');
            navLinks.forEach(function (link) {
              if (link.getAttribute('href') === '#' + id) link.classList.remove('hidden');
            });
          });
          if (resultsBox) {
            resultsBox.classList.add('hidden');
            resultsBox.innerHTML = '';
          }
          if (emptyState) emptyState.classList.add('hidden');
          if (metaEl) metaEl.textContent = 'All ' + sections.length + ' sections - press / to search';
          return;
        }

        const matchedSecIds = new Set();
        const ranked = [];
        searchEntries.forEach(function (entry) {
          const ok = tokens.every(function (tok) { return entry.hay.indexOf(tok) !== -1; });
          if (!ok) return;
          matchedSecIds.add(entry.secId);
          const lowText = entry.text.toLowerCase();
          let score = 0;
          if (lowText.indexOf(q) !== -1) score += 40;
          if (entry.kind === 'heading') score += 30;
          else if (entry.kind === 'row' || entry.kind === 'detail') score += 16;
          if (entry.subTitle && entry.subTitle.toLowerCase().indexOf(q) !== -1) score += 12;
          tokens.forEach(function (tok) {
            if (lowText.indexOf(tok) !== -1) score += 8;
          });
          ranked.push({ entry: entry, score: score });
        });

        // Also match section data-keywords / full text if no individual block matched
        sections.forEach(function (sec) {
          const secId = sec.getAttribute('id') || '';
          const kw = (sec.getAttribute('data-keywords') || '').toLowerCase();
          const secAll = (sec.textContent + ' ' + kw).toLowerCase();
          const secMatch = tokens.every(function (tok) { return secAll.indexOf(tok) !== -1; });
          if (secMatch) matchedSecIds.add(secId);
          sec.classList.toggle('hidden', !matchedSecIds.has(secId));
          navLinks.forEach(function (link) {
            if (link.getAttribute('href') === '#' + secId) {
              link.classList.toggle('hidden', !matchedSecIds.has(secId));
            }
          });
        });

        ranked.sort(function (a, b) { return b.score - a.score; });

        if (resultsBox) {
          resultsBox.innerHTML = '';
          if (ranked.length) {
            resultsBox.classList.remove('hidden');
            const head = document.createElement('div');
            head.className = 'docs-search-results-head';
            head.textContent =
              ranked.length + ' matching ' + (ranked.length === 1 ? 'item' : 'items') +
              ' across ' + matchedSecIds.size + ' ' + (matchedSecIds.size === 1 ? 'section' : 'sections') +
              ' (click any result to jump)';
            resultsBox.appendChild(head);

            const list = document.createElement('div');
            list.className = 'docs-result-list';
            ranked.slice(0, 24).forEach(function (r) {
              const e = r.entry;
              const btn = document.createElement('button');
              btn.type = 'button';
              btn.className = 'docs-result-item';
              const pathDiv = document.createElement('div');
              pathDiv.className = 'docs-result-path';
              pathDiv.textContent = e.subTitle && e.subTitle !== e.secTitle ? (e.secTitle + ' -> ' + e.subTitle) : e.secTitle;
              const snipDiv = document.createElement('div');
              snipDiv.className = 'docs-result-snippet';
              renderSnippetWithMarks(snipDiv, e.text, tokens);
              btn.appendChild(pathDiv);
              btn.appendChild(snipDiv);
              btn.addEventListener('click', function () {
                e.sec.classList.remove('hidden');
                if (pulseEl) pulseEl.classList.remove('docs-target-pulse');
                pulseEl = e.el;
                e.el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                e.el.classList.add('docs-target-pulse');
                setTimeout(function () {
                  if (e.el) e.el.classList.remove('docs-target-pulse');
                }, 2200);
              });
              list.appendChild(btn);
            });
            resultsBox.appendChild(list);
          } else {
            resultsBox.classList.add('hidden');
          }
        }

        applyInlineHighlights(tokens);

        if (metaEl) {
          metaEl.textContent =
            ranked.length + ' hits in ' + matchedSecIds.size + ' of ' + sections.length +
            ' sections for "' + rawQ + '"';
        }
        if (emptyState) {
          emptyState.classList.toggle('hidden', matchedSecIds.size > 0);
        }
      };

      searchInput.addEventListener('input', applyFilter);
      if (clearBtn) {
        clearBtn.addEventListener('click', function () {
          searchInput.value = '';
          applyFilter();
          searchInput.focus();
        });
      }

      document.addEventListener('keydown', function (e) {
        if (e.key === '/' && document.activeElement !== searchInput && !e.ctrlKey && !e.metaKey) {
          e.preventDefault();
          searchInput.focus();
        }
      });
    }

    if (navLinks.length && sections.length && 'IntersectionObserver' in window) {
      const observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            const id = entry.target.getAttribute('id');
            navLinks.forEach(function (link) {
              link.classList.toggle('is-active', link.getAttribute('href') === '#' + id);
            });
          }
        });
      }, { rootMargin: '-18% 0px -70% 0px' });

      sections.forEach(function (sec) { observer.observe(sec); });
    }
  } catch (err) {
    console.error('Docs helper error:', err);
  }

  // 7. Live GitHub Release Sync (non-blocking, 15-min sessionStorage cache)
  try {
    const CACHE_KEY = 'bw_latest_release_v1';
    const CACHE_TTL_MS = 15 * 60 * 1000;
    const API_URL = 'https://api.github.com/repos/veritus-git/BadWords/releases/latest';

    const parseVer = function (v) {
      return String(v || '').replace(/^v/i, '').split('.').map(function (n) {
        return parseInt(n, 10) || 0;
      });
    };

    const isNewerVer = function (a, b) {
      const pa = parseVer(a);
      const pb = parseVer(b);
      for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
        const va = pa[i] || 0;
        const vb = pb[i] || 0;
        if (va > vb) return true;
        if (va < vb) return false;
      }
      return false;
    };

    const formatMB = function (bytes) {
      if (!bytes || bytes <= 0) return null;
      return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    };

    const formatDateDot = function (iso) {
      if (!iso) return '';
      const d = new Date(iso);
      if (isNaN(d.getTime())) return '';
      const dd = String(d.getUTCDate()).padStart(2, '0');
      const mm = String(d.getUTCMonth() + 1).padStart(2, '0');
      return dd + '.' + mm + '.' + d.getUTCFullYear();
    };

    const appendFormattedInlineMd = function (parent, text) {
      const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`)/g;
      let lastIdx = 0;
      let m;
      while ((m = tokenRe.exec(text)) !== null) {
        if (m.index > lastIdx) {
          parent.appendChild(document.createTextNode(text.slice(lastIdx, m.index)));
        }
        const tok = m[0];
        if (tok.startsWith('**') && tok.endsWith('**')) {
          const strong = document.createElement('strong');
          strong.textContent = tok.slice(2, -2);
          parent.appendChild(strong);
        } else if (tok.startsWith('`') && tok.endsWith('`')) {
          const code = document.createElement('code');
          code.className = 'kbd';
          code.textContent = tok.slice(1, -1);
          parent.appendChild(code);
        }
        lastIdx = tokenRe.lastIndex;
      }
      if (lastIdx < text.length) {
        parent.appendChild(document.createTextNode(text.slice(lastIdx)));
      }
    };

    const parseReleaseBody = function (body) {
      if (!body) return { intro: '', items: [] };
      const rawLines = String(body).split(/\r?\n/);
      let intro = '';
      const items = [];
      let inHtmlBlock = false;
      for (let i = 0; i < rawLines.length; i++) {
        const raw = rawLines[i].trim();
        if (!raw) continue;
        if (/^<(?:table|div|details)\b/i.test(raw)) {
          inHtmlBlock = true;
          continue;
        }
        if (inHtmlBlock) {
          if (/<\/(?:table|div|details)>/i.test(raw)) inHtmlBlock = false;
          continue;
        }
        if (/^#{1,6}\s+/.test(raw)) continue;
        if (/^!\[[^\]]*\]\([^)]+\)/.test(raw)) continue;
        if (/^>\s*/.test(raw)) continue;
        if (/^<[^>]+>/.test(raw)) continue;
        if (/^[-_*]{3,}$/.test(raw)) continue;

        const isBullet = /^[-*•]\s+/.test(raw);
        const cleaned = raw
          .replace(/^[-*•]\s+/, '')
          .replace(/!\[[^\]]*\]\([^)]+\)/g, '')
          .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
          .replace(/[\u2014\u2013]/g, '-')
          .trim();

        if (!cleaned || cleaned.length <= 15) continue;
        if (/^(?:full\s+user\s+guide|full\s+changelog|checksum|download\s*&)/i.test(cleaned)) continue;

        if (isBullet) {
          items.push(cleaned);
        } else if (!intro && !items.length) {
          intro = cleaned.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1');
        }
      }
      if (!intro && items.length) {
        const titles = items.slice(0, 4).map(function (it) {
          const m = it.match(/^\*\*([^*:]+):?\*\*/);
          return m ? m[1].trim() : it.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1').slice(0, 80);
        });
        intro = titles.join(' - ') + '.';
      }
      return { intro: intro, items: items.slice(0, 5) };
    };

    const applyReleaseData = function (rel) {
      if (!rel || !rel.tag_name) return;
      const latestVer = String(rel.tag_name).replace(/^v/i, '').trim();
      if (!latestVer) return;

      // Update live installer sizes even on matching version
      if (Array.isArray(rel.assets)) {
        const sizeMap = {
          'badwords-setup-windows.exe': '[data-bw-size="windows"]',
          'badwords-setup-macos': '[data-bw-size="mac"]',
          'badwords-setup-linux': '[data-bw-size="linux"]'
        };
        rel.assets.forEach(function (asset) {
          const sel = sizeMap[asset.name];
          const mb = formatMB(asset.size);
          if (sel && mb) {
            document.querySelectorAll(sel).forEach(function (el) {
              const arch = el.getAttribute('data-bw-arch') ? (' ' + el.getAttribute('data-bw-arch')) : '';
              el.textContent = 'v' + latestVer + ' - ' + mb + arch;
            });
          }
        });
      }

      const currentAttrEl = document.querySelector('[data-bw-version]');
      const currentVer = currentAttrEl ? currentAttrEl.getAttribute('data-bw-version') : '4.2.0';
      if (!isNewerVer(latestVer, currentVer)) return;

      // Update version labels anywhere marked with data-bw-version
      document.querySelectorAll('[data-bw-version]').forEach(function (el) {
        const tpl = el.getAttribute('data-bw-tpl');
        if (tpl) {
          el.textContent = tpl.replace(/\{ver\}/g, latestVer);
        } else {
          el.textContent = el.textContent.replace(currentVer, latestVer);
        }
        el.setAttribute('data-bw-version', latestVer);
      });

      const dateDot = formatDateDot(rel.published_at);
      const dateEl = document.querySelector('[data-bw-release-date]');
      if (dateEl && dateDot) {
        dateEl.textContent = dateDot;
      }

      const parsed = parseReleaseBody(rel.body);
      const notes = parsed.items;
      const summaryEl = document.querySelector('[data-bw-release-summary]');
      if (summaryEl && parsed.intro) {
        summaryEl.textContent = parsed.intro;
      }

      const releaseListEl = document.querySelector('[data-bw-release-list]');
      if (releaseListEl && notes && notes.length) {
        releaseListEl.innerHTML = '';
        notes.forEach(function (line) {
          const li = document.createElement('li');
          const dot = document.createElement('span');
          dot.className = 'bullet-dot';
          const txt = document.createElement('span');
          appendFormattedInlineMd(txt, line);
          li.appendChild(dot);
          li.appendChild(txt);
          releaseListEl.appendChild(li);
        });
      }

      // Inject newest release card on /changelog if not yet present in static HTML
      const changelogList = document.getElementById('changelogList');
      if (changelogList && !changelogList.querySelector('[data-release-version="' + latestVer + '"]')) {
        const card = document.createElement('article');
        card.className = 'card card-lg card-accent';
        card.setAttribute('data-release-major', String(parseVer(latestVer)[0] || 4));
        card.setAttribute('data-release-version', latestVer);

        const head = document.createElement('div');
        head.className = 'flex flex-wrap items-center justify-between gap-2';
        const h2 = document.createElement('h2');
        h2.className = 'h3-card';
        h2.style.fontSize = '1.32rem';
        const cleanName = String(rel.name || '')
          .replace(/^(?:version\s+)?v?\d+\.\d+\.\d+\s*[-:]?\s*/i, '')
          .trim();
        h2.textContent = 'v' + latestVer + (cleanName ? (' - ' + cleanName) : '');
        const dateSpan = document.createElement('span');
        dateSpan.className = 'mono-meta text-emerald';
        dateSpan.textContent = (rel.published_at || '').slice(0, 10);
        head.appendChild(h2);
        head.appendChild(dateSpan);
        card.appendChild(head);

        if (notes && notes.length) {
          const ul = document.createElement('ul');
          ul.className = 'bullet-list';
          notes.forEach(function (line) {
            const li = document.createElement('li');
            const dot = document.createElement('span');
            dot.className = 'bullet-dot';
            const wrap = document.createElement('div');
            const txt = document.createElement('span');
            appendFormattedInlineMd(txt, line);
            wrap.appendChild(txt);
            li.appendChild(dot);
            li.appendChild(wrap);
            ul.appendChild(li);
          });
          card.appendChild(ul);
        }
        changelogList.insertBefore(card, changelogList.firstChild);
      }
    };

    let cached = null;
    try {
      const raw = sessionStorage.getItem(CACHE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && parsed.ts && (Date.now() - parsed.ts < CACHE_TTL_MS)) {
          cached = parsed.data;
        }
      }
    } catch (_) {}

    if (cached) {
      applyReleaseData(cached);
    } else if (window.fetch) {
      fetch(API_URL, { headers: { Accept: 'application/vnd.github+json' } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (!data || !data.tag_name) return;
          try {
            sessionStorage.setItem(CACHE_KEY, JSON.stringify({ ts: Date.now(), data: data }));
          } catch (_) {}
          applyReleaseData(data);
        })
        .catch(function () {});
    }
  } catch (err) {
    console.error('Live release sync skipped:', err);
  }
})();
