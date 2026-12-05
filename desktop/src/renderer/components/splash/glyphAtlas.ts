import { CONFIG } from './config';

type Glyph = { character: string; color: string };
type Sprite = { x: number; y: number; width: number; height: number; left: number; top: number };
type FontSheet = { glyphs: Map<string, Sprite>; size: number };

export type GlyphAtlas = {
  canvas: HTMLCanvasElement;
  fonts: Map<number, FontSheet>;
  pixelRatio: number;
};

const keyOf = ({ character, color }: Glyph) => `${color}:${character}`;

export function createGlyphAtlas(glyphs: Glyph[], sizes: number[], pixelRatio: number): GlyphAtlas {
  const canvas = document.createElement('canvas');
  const context = canvas.getContext('2d');
  const fonts = new Map<number, FontSheet>();
  if (!context) return { canvas, fonts, pixelRatio };
  const unique = [...new Map(glyphs.filter(({ character }) => character !== ' ').map((glyph) => [keyOf(glyph), glyph])).values()];
  const minimum = Math.floor(Math.min(...sizes));
  const maximum = Math.ceil(Math.max(...sizes));
  const rows: { size: number; y: number; width: number; height: number; left: number; top: number; columns: number }[] = [];
  let height = 0;
  let width = 0;

  // Only fixed font sizes are rasterized, once per scene/DPR, never per animation frame.
  for (let size = minimum; size <= maximum; size++) {
    context.font = `${size}px ${CONFIG.fontFamily}`;
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    const metrics = unique.map(({ character }) => context.measureText(character));
    const left = Math.floor(-Math.max(...metrics.map((metric) => metric.actualBoundingBoxLeft)) * pixelRatio) - 2;
    const top = Math.floor(-Math.max(...metrics.map((metric) => metric.actualBoundingBoxAscent)) * pixelRatio) - 2;
    const cellWidth = Math.ceil(Math.max(...metrics.map((metric) => metric.actualBoundingBoxRight)) * pixelRatio) + 2 - left;
    const cellHeight = Math.ceil(Math.max(...metrics.map((metric) => metric.actualBoundingBoxDescent)) * pixelRatio) + 2 - top;
    const columns = Math.max(1, Math.floor(2048 / cellWidth));
    rows.push({ size, y: height, width: cellWidth, height: cellHeight, left, top, columns });
    width = Math.max(width, Math.min(columns, unique.length) * cellWidth);
    height += Math.ceil(unique.length / columns) * cellHeight;
  }
  canvas.width = width;
  canvas.height = height;
  context.textAlign = 'center';
  context.textBaseline = 'middle';
  for (const row of rows) {
    const sprites = new Map<string, Sprite>();
    context.font = `${row.size}px ${CONFIG.fontFamily}`;
    unique.forEach((glyph, index) => {
      const x = index % row.columns * row.width;
      const y = row.y + Math.floor(index / row.columns) * row.height;
      context.setTransform(pixelRatio, 0, 0, pixelRatio, x - row.left, y - row.top);
      context.fillStyle = glyph.color;
      context.fillText(glyph.character, 0, 0);
      sprites.set(keyOf(glyph), { x, y, width: row.width, height: row.height, left: row.left, top: row.top });
    });
    fonts.set(row.size, { glyphs: sprites, size: row.size });
  }
  return { canvas, fonts, pixelRatio };
}

export function drawGlyph(context: CanvasRenderingContext2D, atlas: GlyphAtlas, glyph: Glyph, fontSize: number) {
  const font = atlas.fonts.get(Math.round(fontSize));
  const sprite = font?.glyphs.get(keyOf(glyph));
  if (!font || !sprite) return;
  const scale = fontSize / font.size / atlas.pixelRatio;
  context.drawImage(atlas.canvas, sprite.x, sprite.y, sprite.width, sprite.height,
    sprite.left * scale, sprite.top * scale, sprite.width * scale, sprite.height * scale);
}
