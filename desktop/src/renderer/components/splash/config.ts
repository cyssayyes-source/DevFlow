export const CONFIG = {
  tracks: {
    count: 12,
    angles: [0, 25, -25, 45, -45, 90, 180, 155, -155, 135, -135, -90],
    fontSizes: [15, 12, 14, 11, 16, 12, 13, 15, 11, 14, 12, 13],
    opacities: [0.78, 0.38, 0.65, 0.32, 0.82, 0.46, 0.58, 0.7, 0.3, 0.6, 0.42, 0.54],
    speed: 104,
    speedVariation: 0.32,
    characterSpacing: 1,
    edgePadding: 64,
  },
  logo: {
    text: 'DevFlow',
    fontSize: 9,
    compactFontSize: 5,
    compactBreakpoint: 640,
    narrowFontSize: 4,
    narrowBreakpoint: 360,
    widthRatio: 0.6,
    compactWidthRatio: 0.84,
    maxWidth: 800,
    heightRatio: 0.34,
    stepX: 0.65,
    stepY: 1.15,
    maskAlpha: 100,
    mutationFraction: 0.012,
    mutationInterval: 1050,
  },
  durations: { flow: 2200, converge: 1400, hold: 2500, disperse: 1200 },
  terminal: {
    inlineScale: 1.55,
    compactInlineScale: 0.62,
    glyphWidthRatio: 1,
    gap: 24,
    compactGap: 10,
    cursorBlinkMs: 600,
    convergeTravelEnd: 0.3,
    disperseTravelStart: 0.5,
  },
  fontFamily: "'JetBrains Mono', 'Fira Code', 'SF Mono', Consolas, monospace",
  colors: {
    background: '#F1F2F4',
    comment: '#707780',
    variable: '#303640',
    keyword: '#075FA6',
    function: '#7746A8',
    string: '#24734B',
  },
} as const;

export type Phase = 'FLOW' | 'CONVERGE' | 'HOLD' | 'DISPERSE';

export const CYCLE_DURATION = Object.values(CONFIG.durations).reduce((sum, value) => sum + value, 0);
