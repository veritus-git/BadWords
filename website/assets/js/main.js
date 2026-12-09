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

  // 2. Interactive 5-Tab Feature Tour (Fast Text-Only Live Preview)
  try {
    const featureTabs = document.querySelectorAll('.feature-tab');
    const featureTitle = document.getElementById('featureTitle');
    const featureBadge = document.getElementById('featureBadge');
    const featureSummary = document.getElementById('featureSummary');
    const featureDemoLabel = document.getElementById('featureDemoLabel');
    const featureDemoBody = document.getElementById('featureDemoBody');
    const featureBullets = document.getElementById('featureBullets');
    const featureFootNote = document.getElementById('featureFootNote');
    const featureDeepLink = document.getElementById('featureDeepLink');

    if (featureTabs.length && featureTitle && featureDemoBody && featureBullets) {
      const makeSpan = function (cls, text) {
        const s = document.createElement('span');
        if (cls) s.className = cls;
        s.textContent = text;
        return s;
      };

      const renderDemoRows = function (rows) {
        featureDemoBody.innerHTML = '';
        rows.forEach(function (row) {
          const div = document.createElement('div');
          div.className = 'feature-demo-row';
          if (row.type === 'transcript') {
            const left = document.createElement('div');
            row.parts.forEach(function (p) {
              left.appendChild(makeSpan(p.cls, p.text));
            });
            div.appendChild(left);
            if (row.tag) div.appendChild(makeSpan('text-muted', row.tag));
          } else {
            div.appendChild(makeSpan('text-muted', row.label));
            div.appendChild(makeSpan(row.valCls || 'text-bright', row.value));
          }
          featureDemoBody.appendChild(div);
        });
      };

      const FEATURE_DATA = {
        verbatim: {
          title: 'True Verbatim Transcription',
          badge: 'CUDA, Vulkan, MLX & CPU',
          summary: 'Standard caption tools clean up speech and hide mistakes. BadWords keeps every stutter, false start, and filler word with exact word timestamps so nothing slips into your cut.',
          demoLabel: 'Live Transcript Canvas Output',
          rows: [
            { type: 'transcript', parts: [
              { cls: 'text-muted', text: '[01:35]  ' },
              { cls: 'tok-retake', text: 'what do you... but where do you get a template...' }
            ], tag: 'Blue - Retake' },
            { type: 'transcript', parts: [
              { cls: 'text-muted', text: '[02:22]  It lives right here. ' },
              { cls: 'tok-cut', text: 'And remember this.' }
            ], tag: 'Red - Mistake' },
            { type: 'transcript', parts: [
              { cls: 'text-muted', text: '[02:26]  ...just type the ' },
              { cls: 'tok-keep', text: 'comment' },
              { cls: '', text: ' cat in front of that path.' }
            ], tag: 'Green - Deviation' }
          ],
          bullets: [
            'Catches every stutter, "um", and false start across ~100 spoken languages.',
            'Groups unintelligible mumbling as (...) blocks you can adjust or lock on the timeline.',
            'Click any word to jump playback and the DaVinci Resolve playhead straight to that moment.'
          ],
          foot: 'Runs Large v3 (default), Large v3 Turbo, Medium, and Small offline.',
          href: '/features#verbatim'
        },
        script: {
          title: 'Smart Script Comparison',
          badge: 'Script Diff & Side-by-Side',
          summary: 'Import a .txt, .docx, or .pdf script and let BadWords match every spoken take against your written lines. Clean 1:1 takes stay untouched while mistakes pop out immediately.',
          demoLabel: 'Script vs Spoken Alignment',
          rows: [
            { type: 'kv', label: 'Script line', value: '"...just type cat in front of that path."', valCls: 'text-bright' },
            { type: 'kv', label: 'Spoken take #1', value: '"...type the comment cat in front..." (flagged)', valCls: 'text-emerald' },
            { type: 'kv', label: 'Hotword boost', value: 'Picks up tech terms & brand names from your script', valCls: 'text-body' }
          ],
          bullets: [
            'Skips clean 1:1 scripted lines so you only review deviations and retakes.',
            'Side-by-Side view compares your original script beside the verbatim transcript.',
            'Includes script-free Standalone Analysis for podcasts, interviews, and gameplay.'
          ],
          foot: 'Works with .txt, .docx, .pdf, or pasted clipboard scripts.',
          href: '/features#script'
        },
        silence: {
          title: 'Instant Silence & Smooth Waveform',
          badge: 'Real-Time Preview & Sliders',
          summary: 'Auto-normalized loudness makes the default -42 dB threshold work reliably across microphones. Drag silence sliders and see cut regions update immediately on the waveform.',
          demoLabel: 'Live Silence & Waveform Controls',
          rows: [
            { type: 'kv', label: 'Auto-Norm Threshold', value: '-42.0 dB (consistent across mics)', valCls: 'text-emerald' },
            { type: 'kv', label: 'Smart Pause Cleanup', value: 'Catches short breaths, coughs & desk bumps in pauses', valCls: 'text-bright' },
            { type: 'kv', label: 'Waveform Editing', value: 'Drag word edges, lock cuts with padlocks, hold C to scrub', valCls: 'text-body' }
          ],
          bullets: [
            'Tune silence threshold, pause percentage, min clip, and padding without waiting.',
            'Press Space to play with live Skip cuts and up to 150% volume boost.',
            'Use the Silence Detection tab on startup to strip dead air in seconds without AI.'
          ],
          foot: 'Smooth, lag-free waveform zooming and Keep centered playhead follow.',
          href: '/features#silence'
        },
        editor: {
          title: 'Standalone Mode & Multi-NLE',
          badge: 'XML / FCPXML / OTIO / EDL',
          summary: 'No DaVinci Resolve required. Drop MP4, MOV, MKV, or WAV/OGG files straight into BadWords, edit text or waveform boundaries, and export frame-accurate timelines to any editor.',
          demoLabel: 'Supported Input & Export Pipeline',
          rows: [
            { type: 'kv', label: 'Local File Drop', value: 'Multi-file video/audio + configurable proxy threshold', valCls: 'text-bright' },
            { type: 'kv', label: 'Selection & Edits', value: 'Text Select (LMB), Marquee Box, Brush, Inline Word Edit', valCls: 'text-body' },
            { type: 'kv', label: 'Timeline Formats', value: 'FCP7 XML, Apple FCPXML, OpenTimelineIO, CMX 3600 EDL', valCls: 'text-emerald' }
          ],
          bullets: [
            'Auto-converts .ogg, .opus, and .wma audio to compatible 48 kHz .wav on export.',
            'Exact NTSC frame rates (23.976, 29.97, 59.94) and clean Mono vs Stereo audio tracks.',
            'Project saves (.bws) include background autosave and crash recovery.'
          ],
          foot: 'Ready for DaVinci Resolve, Premiere Pro, Final Cut Pro & Kdenlive.',
          href: '/features#standalone'
        },
        assembly: {
          title: 'Assembly Rules & DaVinci Resolve',
          badge: 'Non-Destructive Workflow',
          summary: 'Choose per marker color whether BadWords auto-cuts a clip or keeps it as a colored timeline marker for manual timing tweaks inside DaVinci Resolve.',
          demoLabel: 'Per-Color Assembly & Resolve Bridge',
          rows: [
            { type: 'kv', label: 'Red (Errors) & Silence', value: 'Auto-cut on Assemble (linked video + audio)', valCls: 'text-rose' },
            { type: 'kv', label: 'Blue (Retakes) / Green (Typos)', value: 'Cut or keep as Resolve colored clip markers', valCls: 'text-sky' },
            { type: 'kv', label: 'Resolve Free 21.1+ & Studio', value: 'Lua Bridge + Python Bridge fallback + MAS support', valCls: 'text-emerald' }
          ],
          bullets: [
            'Creates a brand-new timeline copy so original footage and edits stay untouched.',
            'Supports custom non-C: Windows Resolve drives and Mac App Store containers.',
            'Optional Studio .drt mode retains Color grades, Fusion comps, and Fairlight FX.'
          ],
          foot: 'Add custom marker categories (B-Roll, Zoom, SFX) with your own shortcuts.',
          href: '/features#assembly'
        }
      };

      const stageCard = document.querySelector('.feature-stage-card');
      let switchTimer = 0;

      const renderFeature = function (key) {
        const data = FEATURE_DATA[key];
        if (!data) return;

        if (stageCard) {
          stageCard.classList.add('is-switching');
          if (switchTimer) clearTimeout(switchTimer);
        }

        featureTitle.textContent = data.title;
        if (featureBadge) featureBadge.textContent = data.badge;
        if (featureSummary) featureSummary.textContent = data.summary;
        if (featureDemoLabel) featureDemoLabel.textContent = data.demoLabel;
        renderDemoRows(data.rows);
        if (featureFootNote) featureFootNote.textContent = data.foot;
        if (featureDeepLink) featureDeepLink.setAttribute('href', data.href);

        featureBullets.innerHTML = '';
        data.bullets.forEach(function (text) {
          const li = document.createElement('li');
          const dot = document.createElement('span');
          dot.className = 'bullet-dot';
          const span = document.createElement('span');
          span.textContent = text;
          li.appendChild(dot);
          li.appendChild(span);
          featureBullets.appendChild(li);
        });

        featureTabs.forEach(function (btn) {
          const active = btn.getAttribute('data-feature-tab') === key;
          btn.classList.toggle('is-active', active);
          btn.setAttribute('aria-selected', String(active));
        });

        if (stageCard) {
          switchTimer = setTimeout(function () {
            stageCard.classList.remove('is-switching');
          }, 90);
        }
      };

      featureTabs.forEach(function (btn) {
        btn.addEventListener('click', function () {
          renderFeature(btn.getAttribute('data-feature-tab'));
        });
      });
    }
  } catch (err) {
    console.error('Feature showcase error:', err);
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

  // 6. Docs Search + Match Counter + Active TOC Highlighter
  try {
    const searchInput = document.getElementById('docsSearchInput');
    const clearBtn = document.getElementById('docsSearchClear');
    const metaEl = document.getElementById('docsSearchMeta');
    const emptyState = document.getElementById('docsEmptyState');
    const sections = document.querySelectorAll('.docs-article section');
    const navLinks = document.querySelectorAll('.docs-nav a');

    if (searchInput && sections.length) {
      const applyFilter = function () {
        const q = searchInput.value.trim().toLowerCase();
        if (clearBtn) clearBtn.classList.toggle('hidden', !q);
        let visibleCount = 0;

        sections.forEach(function (sec) {
          const id = sec.getAttribute('id');
          const keywords = (sec.getAttribute('data-keywords') || '').toLowerCase();
          const match = !q || sec.textContent.toLowerCase().indexOf(q) !== -1 || keywords.indexOf(q) !== -1;
          sec.classList.toggle('hidden', !match);
          if (match) visibleCount++;
          navLinks.forEach(function (link) {
            if (link.getAttribute('href') === '#' + id) {
              link.classList.toggle('hidden', !match);
            }
          });
        });

        if (metaEl) {
          metaEl.textContent = q
            ? (visibleCount + ' of ' + sections.length + ' sections match "' + searchInput.value.trim() + '"')
            : ('All ' + sections.length + ' sections - press / to search');
        }
        if (emptyState) {
          emptyState.classList.toggle('hidden', visibleCount > 0);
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

    const summarizeNotes = function (body) {
      if (!body) return '';
      const lines = String(body).split(/\r?\n/).map(function (l) {
        return l.replace(/^[-*•#\s]+/, '').replace(/\[([^\]]+)\]\([^)]+\)/g, '$1').trim();
      }).filter(function (l) {
        return l.length > 15 && !/^full changelog/i.test(l) && !/^checksum/i.test(l);
      });
      if (!lines.length) return '';
      return lines.slice(0, 3);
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

      const notes = summarizeNotes(rel.body);
      const summaryEl = document.querySelector('[data-bw-release-summary]');
      if (summaryEl && notes && notes.length) {
        summaryEl.textContent = notes[0];
      }

      const releaseListEl = document.querySelector('[data-bw-release-list]');
      if (releaseListEl && notes && notes.length) {
        releaseListEl.innerHTML = '';
        notes.forEach(function (line) {
          const li = document.createElement('li');
          const dot = document.createElement('span');
          dot.className = 'bullet-dot';
          const txt = document.createElement('span');
          txt.textContent = line;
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
        h2.style.fontSize = '1.35rem';
        h2.textContent = 'v' + latestVer + (rel.name && rel.name !== rel.tag_name ? (' - ' + rel.name.replace(/^v?\d+\.\d+\.\d+\s*[-:]?\s*/i, '')) : ' - Latest Release');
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
            const txt = document.createElement('span');
            txt.textContent = line;
            li.appendChild(dot);
            li.appendChild(txt);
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
