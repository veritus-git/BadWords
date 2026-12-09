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

  // 2. Interactive 5-Tab Feature Tour + 1:1 Mini-BadWords Simulator (demo.bws)
  try {
    const featureTabs = document.querySelectorAll('.feature-tab');
    const featureTitle = document.getElementById('featureTitle');
    const featureBadge = document.getElementById('featureBadge');
    const featureSummary = document.getElementById('featureSummary');
    const featureFootNote = document.getElementById('featureFootNote');
    const featureDeepLink = document.getElementById('featureDeepLink');
    const simWin = document.getElementById('bwSimWindow');

    if (featureTabs.length && featureTitle && simWin) {
      const simTranscript = document.getElementById('bwSimTranscript');
      const simWave = document.getElementById('bwSimWave');
      const simWaveWrap = document.getElementById('bwSimWaveWrap');
      const simSaved = document.getElementById('bwSimSaved');
      const simClock = document.getElementById('bwSimClock');
      const simThresh = document.getElementById('bwSimThresh');
      const simThreshVal = document.getElementById('bwSimThreshVal');
      const simContextText = document.getElementById('bwSimContextText');
      const simRuleHint = document.getElementById('bwSimRuleHint');
      const simPlayBtn = document.getElementById('bwSimPlay');
      const simSkipCuts = document.getElementById('bwSimSkipCuts');
      const simResetBtn = document.getElementById('bwSimReset');
      const brushBtns = simWin.querySelectorAll('.bw-brush-btn');

      const T_START = 15.0;
      const T_END = 53.5;
      const T_SPAN = T_END - T_START;

      // Exact downsampled 160-bin envelope from .dev_workspace/mockup_assets/demo.bws (15.0s-53.5s)
      const WAVE_PEAKS = [
        0.80,0.70,0.07,0.53,0.87,0.57,0.03,0.69,0.03,0.03,0.98,0.98,0.58,0.55,0.67,0.14,
        0.03,0.03,0.93,0.49,0.07,0.14,0.56,0.27,0.07,0.42,0.46,0.53,0.43,0.03,0.03,0.49,
        0.56,0.35,0.24,0.25,0.40,0.45,0.34,0.13,0.22,0.03,0.03,0.03,0.03,0.07,0.10,0.34,
        0.25,0.03,0.03,0.12,0.08,0.15,0.13,0.11,0.10,0.11,0.09,0.03,0.07,0.19,0.14,0.10,
        0.14,0.04,0.03,0.03,0.03,0.03,0.98,0.09,0.47,0.39,0.89,0.43,0.38,0.34,0.31,0.41,
        0.23,0.46,0.39,0.27,0.39,0.46,0.17,0.41,0.03,0.27,0.32,0.44,0.56,0.56,0.03,0.47,
        0.74,0.74,0.59,0.43,0.22,0.47,0.20,0.03,0.63,0.48,0.40,0.03,0.53,0.18,0.09,0.79,
        0.34,0.65,0.45,0.04,0.03,0.03,0.03,0.03,0.03,0.03,0.03,0.03,0.03,0.03,0.03,0.06,
        0.92,0.47,0.54,0.43,0.94,0.54,0.48,0.36,0.54,0.21,0.03,0.03,0.38,0.61,0.45,0.71,
        0.41,0.39,0.40,0.60,0.03,0.13,0.39,0.46,0.38,0.03,0.62,0.59,0.50,0.19,0.13,0.03
      ];

      // Real word timings from demo.bws (15.08s-53.20s)
      const BASE_LINES = [
        {
          ts: '[00:15]',
          words: [
            { t0: 15.08, t1: 15.32, w: 'So,', s: 'repeat' },
            { t0: 15.56, t1: 15.72, w: 'first,', s: 'repeat' },
            { t0: 15.86, t1: 16.06, w: "let's", s: 'repeat' },
            { t0: 16.12, t1: 16.58, w: 'open...', s: 'repeat' },
            { t0: 17.56, t1: 17.78, w: "let's", s: 'repeat' },
            { t0: 17.80, t1: 18.02, w: 'open', s: 'repeat' },
            { t0: 18.04, t1: 18.18, w: 'the,', s: 'repeat' },
            { t0: 18.42, t1: 18.88, w: 'uh...', s: 'repeat' },
            { t0: 18.88, t1: 19.36, w: 'project', s: 'repeat' },
            { t0: 19.44, t1: 20.06, w: 'settings', s: 'repeat' },
            { t0: 20.06, t1: 20.22, w: 'and', s: 'repeat' },
            { t0: 20.24, t1: 20.46, w: 'check', s: 'repeat' },
            { t0: 20.46, t1: 20.66, w: 'the', s: 'repeat' },
            { t0: 20.76, t1: 21.84, w: 'FCPXML', s: 'repeat' },
            { t0: 22.02, t1: 22.76, w: 'export.', s: 'repeat' },
            { t0: 23.02, t1: 27.60, w: '(...)', s: 'ok', inaud: true }
          ]
        },
        {
          ts: '[00:27]',
          words: [
            { t0: 27.60, t1: 27.94, w: 'Wait,', s: 'bad' },
            { t0: 27.96, t1: 28.08, w: 'did', s: 'bad' },
            { t0: 28.10, t1: 28.14, w: 'I', s: 'bad' },
            { t0: 28.16, t1: 28.34, w: 'say', s: 'bad' },
            { t0: 28.40, t1: 28.74, w: 'XRT', s: 'bad' },
            { t0: 28.76, t1: 28.88, w: 'or', s: 'bad' },
            { t0: 28.94, t1: 29.10, w: 'D?', s: 'bad' },
            { t0: 29.18, t1: 29.40, w: 'Ok,', s: 'bad' },
            { t0: 29.42, t1: 29.52, w: 'let', s: 'bad' },
            { t0: 29.56, t1: 29.66, w: 'me', s: 'bad' },
            { t0: 29.70, t1: 29.88, w: 'redo', s: 'bad' },
            { t0: 29.92, t1: 30.18, w: 'that.', s: 'bad' },
            { t0: 30.18, t1: 31.86, w: '(...)', s: 'ok', inaud: true }
          ]
        },
        {
          ts: '[00:31]',
          words: [
            { t0: 31.86, t1: 32.16, w: 'First,', s: 'ok' },
            { t0: 32.28, t1: 32.48, w: "let's", s: 'ok' },
            { t0: 32.50, t1: 32.72, w: 'open', s: 'ok' },
            { t0: 32.74, t1: 32.88, w: 'the', s: 'ok' },
            { t0: 32.92, t1: 33.34, w: 'project', s: 'ok' },
            { t0: 33.42, t1: 34.04, w: 'settings', s: 'ok' },
            { t0: 34.10, t1: 34.24, w: 'in', s: 'ok' },
            { t0: 34.28, t1: 34.80, w: 'DaVinci', s: 'ok' },
            { t0: 34.84, t1: 35.18, w: 'Resolve', s: 'ok' },
            { t0: 35.18, t1: 35.34, w: 'and', s: 'ok' },
            { t0: 35.36, t1: 35.58, w: 'check', s: 'ok' },
            { t0: 35.58, t1: 35.72, w: 'the', s: 'ok' },
            { t0: 35.76, t1: 36.70, w: 'FCPXML,', s: 'ok' },
            { t0: 36.88, t1: 37.38, w: 'exported', s: 'typo' },
            { t0: 37.38, t1: 37.46, w: 'at', s: 'ok' },
            { t0: 37.48, t1: 38.44, w: '23.976', s: 'ok' },
            { t0: 38.54, t1: 38.86, w: 'frames', s: 'ok' },
            { t0: 38.88, t1: 39.00, w: 'per', s: 'ok' },
            { t0: 39.04, t1: 39.50, w: 'second.', s: 'ok' }
          ]
        },
        {
          ts: '[00:46]',
          words: [
            { t0: 46.12, t1: 46.46, w: 'Now,', s: 'ok' },
            { t0: 46.50, t1: 46.60, w: 'the', s: 'ok' },
            { t0: 46.66, t1: 47.08, w: 'trickiest', s: 'ok' },
            { t0: 47.12, t1: 47.34, w: 'part', s: 'ok' },
            { t0: 47.34, t1: 47.48, w: 'is,', s: 'bad' },
            { t0: 47.52, t1: 47.82, w: 'um...', s: 'bad' },
            { t0: 48.00, t1: 48.20, w: 'is', s: 'ok' },
            { t0: 48.24, t1: 48.62, w: 'handling', s: 'ok' },
            { t0: 48.66, t1: 49.40, w: 'config.yaml', s: 'ok' },
            { t0: 49.50, t1: 49.58, w: 'on', s: 'ok' },
            { t0: 49.60, t1: 49.68, w: 'a', s: 'ok' },
            { t0: 49.70, t1: 50.00, w: 'GTX', s: 'ok' },
            { t0: 50.04, t1: 50.80, w: '1020...', s: 'bad' },
            { t0: 51.34, t1: 52.28, w: '1080 Ti.', s: 'ok' },
            { t0: 52.34, t1: 52.60, w: 'When', s: 'ok' },
            { t0: 52.62, t1: 52.72, w: 'you', s: 'ok' },
            { t0: 52.74, t1: 52.94, w: 'click', s: 'ok' },
            { t0: 52.96, t1: 53.20, w: 'start...', s: 'ok' }
          ]
        }
      ];

      const FEATURE_DATA = {
        verbatim: {
          title: 'True Verbatim Transcription',
          badge: 'CUDA, Vulkan, MLX & CPU',
          summary: 'Standard caption tools clean up speech and hide mistakes. BadWords keeps every stutter, false start, and filler word verbatim - try painting words or scrubbing the real demo.bws timeline below.',
          ctx: 'Verbatim Canvas - Click any word to paint with your selected brush, or press Play.',
          rule: 'Auto-cut: Red + Blue + Silence',
          brush: 'bad',
          thresh: -42,
          foot: 'Runs Large v3 (default), Large v3 Turbo, Medium, and Small offline across ~100 languages.',
          href: '/features#verbatim'
        },
        script: {
          title: 'Smart Script Comparison',
          badge: 'Script Diff & Side-by-Side',
          summary: 'Import a .txt, .docx, or .pdf script to spot off-script deviations in Green while leaving clean takes untouched. Click "exported" below or switch brushes with keys 1-4.',
          ctx: 'Script Diff: "...check the FCPXML [at / exported] 23.976 frames per second." (Green = Deviation)',
          rule: 'Green Deviation keeps take by default (toggle per color)',
          brush: 'typo',
          thresh: -42,
          foot: 'Supports Side-by-Side Diff View and hotwords extracted automatically from your script.',
          href: '/features#script'
        },
        silence: {
          title: 'Instant Silence & Smooth Waveform',
          badge: 'Real-Time Preview & Sliders',
          summary: 'Drag the Silence Threshold slider below from -42 dB up to -20 dB and watch pauses update instantaneously across the real waveform without waiting on disk renders.',
          ctx: 'Live Silence Engine - Drag Silence Threshold slider or click the waveform to scrub.',
          rule: 'Auto-Norm keeps -42 dB consistent across mics',
          brush: 'ok',
          thresh: -34,
          foot: '60-144 FPS waveform with draggable cut edges, cut padlocks, and Skip cuts playback.',
          href: '/features#silence'
        },
        editor: {
          title: 'Standalone Mode & Multi-NLE',
          badge: 'XML / FCPXML / OTIO / EDL',
          summary: 'Drop MP4, MOV, MKV, or WAV/OGG files directly in File Mode (no Resolve needed), mark mistakes or fix typos inline, and export frame-accurate cuts to any editor.',
          ctx: 'Standalone Mode - Local proxy threshold + non-blocking .ogg/.opus to 48 kHz .wav export.',
          rule: 'Outputs FCP7 XML, FCPXML, OTIO, and CMX 3600 EDL',
          brush: 'repeat',
          thresh: -42,
          foot: 'Project saves (.bws) include autosave, undo stack, and Mono/Stereo track preservation.',
          href: '/features#standalone'
        },
        assembly: {
          title: 'Assembly Rules & DaVinci Resolve',
          badge: 'Non-Destructive Workflow',
          summary: 'Choose per marker color whether BadWords auto-cuts clips or leaves them as Resolve timeline markers (heatmap). Works with Resolve Free 21.1+ Lua Bridge, Studio .drt, and MAS.',
          ctx: 'DaVinci Resolve - Assemble keeps Red/Silence cut while Green/Blue become colored markers.',
          rule: 'Non-destructive: builds a new linked timeline copy',
          brush: 'bad',
          thresh: -42,
          foot: 'Supports custom non-C: Windows Resolve drives and Studio Fusion/Color retention.',
          href: '/features#assembly'
        }
      };

      let wordsState = [];
      let wordEls = [];
      let activeBrush = 'bad';
      let thresholdDb = -42;
      let playhead = 15.08;
      let isPlaying = false;
      let lastRafTs = 0;
      let rafId = 0;
      let draggingWave = false;

      const formatClock = function (sec) {
        const s = Math.max(0, sec);
        const mins = Math.floor(s / 60);
        const rem = (s % 60).toFixed(2).padStart(5, '0');
        return String(mins).padStart(2, '0') + ':' + rem;
      };

      const isCutStatus = function (status) {
        return status === 'bad' || status === 'repeat';
      };

      const getCutIntervals = function () {
        const intervals = [];
        // Threshold mapping: -48 dB -> peak <= 0.045, -14 dB -> peak <= 0.34
        const silAmp = 0.045 + ((thresholdDb + 48) / 34) * 0.30;
        const binDur = T_SPAN / WAVE_PEAKS.length;
        for (let i = 0; i < WAVE_PEAKS.length; i++) {
          if (WAVE_PEAKS[i] <= silAmp) {
            const b0 = T_START + i * binDur;
            const b1 = b0 + binDur;
            if (intervals.length && intervals[intervals.length - 1].kind === 'sil' && b0 <= intervals[intervals.length - 1].t1 + 0.01) {
              intervals[intervals.length - 1].t1 = b1;
            } else {
              intervals.push({ t0: b0, t1: b1, kind: 'sil' });
            }
          }
        }
        wordsState.forEach(function (w) {
          if (w.s === 'bad' || w.s === 'repeat' || w.s === 'typo') {
            intervals.push({ t0: w.t0, t1: w.t1, kind: w.s });
          }
        });
        return intervals;
      };

      const computeSavedMetrics = function () {
        // Merge actually-cut intervals (sil + bad + repeat) to avoid double counting
        const merged = [];
        getCutIntervals()
          .filter(function (iv) { return iv.kind !== 'typo'; })
          .sort(function (a, b) { return a.t0 - b.t0; })
          .forEach(function (iv) {
            if (!merged.length || iv.t0 > merged[merged.length - 1][1]) {
              merged.push([iv.t0, iv.t1]);
            } else {
              merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], iv.t1);
            }
          });
        let cutSec = 0;
        merged.forEach(function (r) { cutSec += (r[1] - r[0]); });
        const pct = Math.min(99, Math.round((cutSec / T_SPAN) * 100));
        if (simSaved) simSaved.textContent = 'Cut: ' + cutSec.toFixed(1) + 's (' + pct + '%)';
        return merged;
      };

      const drawWave = function () {
        if (!simWave || !simWaveWrap) return;
        const rect = simWaveWrap.getBoundingClientRect();
        const w = Math.max(240, Math.round(rect.width || 600));
        const h = 76;
        const dpr = window.devicePixelRatio || 1;
        if (simWave.width !== Math.round(w * dpr) || simWave.height !== Math.round(h * dpr)) {
          simWave.width = Math.round(w * dpr);
          simWave.height = Math.round(h * dpr);
        }
        const ctx = simWave.getContext('2d');
        if (!ctx) return;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.fillStyle = '#121212';
        ctx.fillRect(0, 0, w, h);

        // Background color regions
        const intervals = getCutIntervals();
        intervals.forEach(function (iv) {
          const x0 = ((iv.t0 - T_START) / T_SPAN) * w;
          const x1 = ((iv.t1 - T_START) / T_SPAN) * w;
          if (iv.kind === 'sil') ctx.fillStyle = 'rgba(113, 113, 122, 0.22)';
          else if (iv.kind === 'bad') ctx.fillStyle = 'rgba(239, 68, 68, 0.28)';
          else if (iv.kind === 'repeat') ctx.fillStyle = 'rgba(56, 189, 248, 0.24)';
          else ctx.fillStyle = 'rgba(35, 165, 89, 0.26)';
          ctx.fillRect(x0, 0, Math.max(1.5, x1 - x0), h);
        });

        // Subtle center baseline
        ctx.fillStyle = 'rgba(255, 255, 255, 0.08)';
        ctx.fillRect(0, h / 2, w, 1);

        // Mirrored waveform bars from real demo.bws peaks
        const step = w / WAVE_PEAKS.length;
        const barW = Math.max(1.5, step - 1);
        const silAmp = 0.045 + ((thresholdDb + 48) / 34) * 0.30;
        for (let i = 0; i < WAVE_PEAKS.length; i++) {
          const amp = WAVE_PEAKS[i];
          const tMid = T_START + ((i + 0.5) / WAVE_PEAKS.length) * T_SPAN;
          let color = '#e4e4e7';
          if (amp <= silAmp) {
            color = '#52525b';
          } else {
            for (let j = 0; j < wordsState.length; j++) {
              if (tMid >= wordsState[j].t0 && tMid <= wordsState[j].t1) {
                if (wordsState[j].s === 'bad') color = '#fca5a5';
                else if (wordsState[j].s === 'repeat') color = '#7dd3fc';
                else if (wordsState[j].s === 'typo') color = '#86efac';
                break;
              }
            }
          }
          const barH = Math.max(2, amp * (h - 14));
          ctx.fillStyle = color;
          ctx.fillRect(i * step, (h - barH) / 2, barW, barH);
        }

        // Crisp BadWords red playhead + top triangle marker
        const px = Math.max(1, Math.min(w - 1, ((playhead - T_START) / T_SPAN) * w));
        ctx.fillStyle = '#ef4444';
        ctx.fillRect(px - 0.75, 0, 1.5, h);
        ctx.beginPath();
        ctx.moveTo(px - 5, 0);
        ctx.lineTo(px + 5, 0);
        ctx.lineTo(px, 7);
        ctx.closePath();
        ctx.fill();
      };

      const syncPlayingHighlight = function () {
        if (simClock) simClock.textContent = formatClock(playhead);
        for (let i = 0; i < wordsState.length; i++) {
          const w = wordsState[i];
          const hit = playhead >= w.t0 && playhead <= w.t1;
          if (wordEls[i]) wordEls[i].classList.toggle('is-playing', hit);
        }
      };

      const renderWordClass = function (el, item) {
        el.className = 'bw-w';
        if (item.inaud) el.classList.add('is-inaud');
        if (item.s === 'bad') el.classList.add('is-bad');
        else if (item.s === 'repeat') el.classList.add('is-repeat');
        else if (item.s === 'typo') el.classList.add('is-typo');
      };

      const buildTranscript = function () {
        wordsState = [];
        wordEls = [];
        if (!simTranscript) return;
        simTranscript.innerHTML = '';
        BASE_LINES.forEach(function (line) {
          const row = document.createElement('div');
          row.className = 'bw-tr-line';
          const ts = document.createElement('span');
          ts.className = 'bw-tr-ts';
          ts.textContent = line.ts;
          const wrap = document.createElement('span');
          wrap.className = 'bw-tr-words';

          line.words.forEach(function (srcW) {
            const item = { t0: srcW.t0, t1: srcW.t1, w: srcW.w, s: srcW.s, inaud: !!srcW.inaud };
            const idx = wordsState.length;
            wordsState.push(item);

            const el = document.createElement('span');
            el.textContent = item.w;
            el.setAttribute('data-widx', String(idx));
            renderWordClass(el, item);
            el.addEventListener('click', function () {
              // Toggle back to clean if clicking same active brush, else paint brush
              item.s = (item.s === activeBrush) ? 'ok' : activeBrush;
              renderWordClass(el, item);
              playhead = item.t0 + 0.02;
              computeSavedMetrics();
              syncPlayingHighlight();
              drawWave();
            });
            wordEls.push(el);
            wrap.appendChild(el);
          });

          row.appendChild(ts);
          row.appendChild(wrap);
          simTranscript.appendChild(row);
        });
        computeSavedMetrics();
        syncPlayingHighlight();
        drawWave();
      };

      const setBrush = function (brush) {
        activeBrush = brush;
        brushBtns.forEach(function (btn) {
          btn.classList.toggle('is-active', btn.getAttribute('data-brush') === brush);
        });
      };

      brushBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          setBrush(btn.getAttribute('data-brush'));
        });
      });

      if (simThresh) {
        simThresh.addEventListener('input', function () {
          thresholdDb = Number(simThresh.value);
          if (simThreshVal) simThreshVal.textContent = String(thresholdDb) + ' dB';
          computeSavedMetrics();
          drawWave();
        });
      }

      const scrubFromClientX = function (clientX) {
        if (!simWaveWrap) return;
        const rect = simWaveWrap.getBoundingClientRect();
        const frac = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
        playhead = T_START + frac * T_SPAN;
        syncPlayingHighlight();
        drawWave();
      };

      if (simWaveWrap) {
        simWaveWrap.addEventListener('pointerdown', function (e) {
          draggingWave = true;
          try { simWaveWrap.setPointerCapture(e.pointerId); } catch (_) {}
          scrubFromClientX(e.clientX);
        });
        simWaveWrap.addEventListener('pointermove', function (e) {
          if (draggingWave) scrubFromClientX(e.clientX);
        });
        simWaveWrap.addEventListener('pointerup', function () { draggingWave = false; });
        simWaveWrap.addEventListener('pointercancel', function () { draggingWave = false; });
      }

      const stopPlayback = function () {
        isPlaying = false;
        if (rafId) cancelAnimationFrame(rafId);
        rafId = 0;
        if (simPlayBtn) simPlayBtn.textContent = 'Play Preview';
      };

      const tickPlayback = function (now) {
        if (!isPlaying) return;
        const dt = lastRafTs ? Math.min(0.08, (now - lastRafTs) / 1000) : 0.016;
        lastRafTs = now;
        playhead += dt;

        if (simSkipCuts && simSkipCuts.checked) {
          const cutRanges = computeSavedMetrics();
          for (let i = 0; i < cutRanges.length; i++) {
            if (playhead >= cutRanges[i][0] && playhead < cutRanges[i][1]) {
              playhead = cutRanges[i][1] + 0.01;
              break;
            }
          }
        }
        if (playhead >= T_END) {
          playhead = T_START;
        }
        syncPlayingHighlight();
        drawWave();
        rafId = requestAnimationFrame(tickPlayback);
      };

      if (simPlayBtn) {
        simPlayBtn.addEventListener('click', function () {
          if (isPlaying) {
            stopPlayback();
          } else {
            isPlaying = true;
            lastRafTs = 0;
            simPlayBtn.textContent = 'Pause Preview';
            rafId = requestAnimationFrame(tickPlayback);
          }
        });
      }

      if (simResetBtn) {
        simResetBtn.addEventListener('click', function () {
          stopPlayback();
          thresholdDb = -42;
          if (simThresh) simThresh.value = '-42';
          if (simThreshVal) simThreshVal.textContent = '-42 dB';
          playhead = 15.08;
          setBrush('bad');
          buildTranscript();
        });
      }

      // Keyboard 1-4 brush switching when simulator area is focused
      simWin.setAttribute('tabindex', '0');
      simWin.addEventListener('keydown', function (e) {
        if (e.key === '1') setBrush('bad');
        else if (e.key === '2') setBrush('repeat');
        else if (e.key === '3') setBrush('typo');
        else if (e.key === '4') setBrush('ok');
        else if (e.key === ' ') {
          e.preventDefault();
          if (simPlayBtn) simPlayBtn.click();
        }
      });

      window.addEventListener('resize', drawWave, { passive: true });
      buildTranscript();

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
        if (simContextText) simContextText.textContent = data.ctx;
        if (simRuleHint) simRuleHint.textContent = data.rule;
        if (featureFootNote) featureFootNote.textContent = data.foot;
        if (featureDeepLink) featureDeepLink.setAttribute('href', data.href);

        if (data.brush) setBrush(data.brush);
        if (typeof data.thresh === 'number' && simThresh) {
          thresholdDb = data.thresh;
          simThresh.value = String(data.thresh);
          if (simThreshVal) simThreshVal.textContent = String(data.thresh) + ' dB';
          computeSavedMetrics();
          drawWave();
        }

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
