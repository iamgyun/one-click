(() => {
  'use strict';

  let context, master, noise;

  function enable(on) {
    if (!on) {
      if (master) master.disconnect();
      if (context && context.state !== 'closed') context.close().catch(() => {});
      context = master = noise = null;
      return;
    }
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio) return;
    try {
      if (!context || context.state === 'closed') {
        context = new Audio();
        master = context.createGain();
        master.gain.value = 0.16;
        master.connect(context.destination);
        noise = null;
      }
      if (context.state !== 'running') context.resume().catch(() => {});
    } catch {
      enable(false);
    }
  }

  function envelope(node, time, duration, level, attack) {
    const amp = context.createGain();
    amp.gain.setValueAtTime(0, time);
    amp.gain.linearRampToValueAtTime(level, time + attack);
    amp.gain.exponentialRampToValueAtTime(0.0001, time + duration);
    node.connect(amp);
    amp.connect(master);
  }

  // Pitch points are spaced evenly over the note.
  function tone(time, duration, pitches, level, attack = 0.004, type = 'sine') {
    const osc = context.createOscillator();
    osc.type = type;
    osc.frequency.setValueAtTime(pitches[0], time);
    for (let i = 1; i < pitches.length; i++) {
      osc.frequency.exponentialRampToValueAtTime(pitches[i], time + duration * i / (pitches.length - 1));
    }
    envelope(osc, time, duration, level, attack);
    osc.start(time);
    osc.stop(time + duration);
  }

  function rustle(time, duration, from, to, level, attack = 0.003, q = 0.8) {
    if (!noise) {
      noise = context.createBuffer(1, context.sampleRate, context.sampleRate);
      const data = noise.getChannelData(0);
      for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    }
    const src = context.createBufferSource();
    src.buffer = noise;
    src.loop = true;
    const filter = context.createBiquadFilter();
    filter.type = 'bandpass';
    filter.Q.value = q;
    filter.frequency.setValueAtTime(from, time);
    filter.frequency.exponentialRampToValueAtTime(to, time + duration);
    src.connect(filter);
    envelope(filter, time, duration, level, attack);
    src.start(time, Math.random());
    src.stop(time + duration);
  }

  function dawn(t) {
    rustle(t, 5.2, 480, 850, 0.14, 1.1);
    rustle(t + 1.5, 3.8, 1500, 700, 0.054, 1.2);
    const calls = [
      [0.18, 0.16, 1], [0.44, 0.12, 1.08], [1.24, 0.19, 0.9],
      [2.05, 0.13, 1.04], [2.29, 0.18, 0.96], [3.42, 0.17, 1.02]
    ];
    calls.forEach(([delay, length, pitch], i) => {
      const start = t + delay + Math.random() * 0.025;
      const ratio = pitch * (0.98 + Math.random() * 0.04);
      const contour = i % 2 ? [3250, 4650, 3950, 3120, 2850] : [2830, 4000, 4480, 3220, 3600];
      const notes = contour.map(hz => hz * ratio);
      tone(start, length, notes, 0.075, length * 0.34);
      tone(start, length * 0.92, notes.map(hz => hz * 1.98), 0.01, length * 0.24);
      rustle(start, length, notes[0], notes[2], 0.05, 0.015, 4);
    });
  }

  function play(id) {
    if (!context || context.state === 'closed') return;
    const t = context.currentTime + 0.008;
    switch (id) {
      case 'start':
        [659, 988, 1318].forEach((hz, i) => {
          tone(t + i * 0.11, 1.15, [hz], 0.18 / (1 + i * 0.3), 0.012);
          tone(t + i * 0.11, 0.36, [hz * 2.71], 0.033);
        });
        break;
      case 'coffee':
        [0, 0.075, 0.195].forEach((delay, i) => {
          const hz = [1870, 2420, 1660][i];
          tone(t + delay, 0.24, [hz], 0.11, 0.002);
          tone(t + delay, 0.14, [hz * 1.56], 0.06, 0.002);
          rustle(t + delay, 0.04, 4400, 2000, 0.12);
        });
        break;
      case 'lock':
        rustle(t, 0.09, 2700, 800, 0.4);
        rustle(t + 0.095, 0.16, 1350, 360, 0.54);
        tone(t + 0.095, 0.19, [310, 92], 0.34, 0.002, 'triangle');
        tone(t + 0.11, 0.85, [117, 73], 0.23, 0.028);
        break;
      case 'ping':
        tone(t, 0.25, [740], 0.16, 0.012);
        tone(t + 0.145, 0.36, [988], 0.14, 0.012);
        break;
      case 'spin':
        for (let i = 0; i <= 25; i++) {
          const f = i / 25;
          const time = t + 2.55 * (0.35 * f + 0.65 * f ** 3);
          tone(time, 0.045, [1190 - 380 * f, 490], 0.12, 0.002, 'triangle');
          rustle(time, 0.033, 2900, 1450, 0.14);
        }
        break;
      case 'rewind':
        rustle(t, 0.62, 450, 3500, 0.16, 0.34);
        tone(t, 0.48, [220, 405, 790, 620], 0.085, 0.29);
        break;
      case 'send':
        tone(t, 0.31, [465, 810, 980], 0.12, 0.05);
        rustle(t, 0.22, 650, 1700, 0.09, 0.035);
        break;
      case 'bird':
        dawn(t);
        break;
      case 'paper':
        rustle(t, 0.27, 1200, 3350, 0.22, 0.08);
        rustle(t + 0.12, 0.25, 2900, 700, 0.16, 0.055);
        break;
      case 'tap':
        tone(t, 0.055, [580, 320], 0.1, 0.002);
        rustle(t, 0.034, 2100, 900, 0.075);
        break;
    }
  }

  window.storyAudio = { enable, play };
})();
