import { access, mkdir, readFile, writeFile } from 'node:fs/promises';
import { Resvg } from '@resvg/resvg-js';

const source = await readFile(new URL('../../logo_code.txt', import.meta.url), 'utf8').catch((error) => {
  if (error.code !== 'ENOENT') throw error;
  return null;
});
const directory = new URL('../public/assets/', import.meta.url);
if (source === null) {
  // A fresh checkout uses the committed icons; the design source is local-only.
  await Promise.all(['devflow.ico', 'devflow.png'].map((name) => access(new URL(name, directory))));
  console.info('Using committed application icons; local logo source is not present.');
} else {
  const sizes = [16, 24, 32, 48, 64, 128, 256];
  const images = sizes.map((size) => new Resvg(source, { fitTo: { mode: 'width', value: size } }).render().asPng());
  const header = Buffer.alloc(6 + sizes.length * 16);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(sizes.length, 4);
  let offset = header.length;

  // ICO entries contain PNG images at the native Windows title-bar and taskbar sizes.
  sizes.forEach((size, index) => {
    const entry = 6 + index * 16;
    header[entry] = size === 256 ? 0 : size;
    header[entry + 1] = size === 256 ? 0 : size;
    header.writeUInt16LE(1, entry + 4);
    header.writeUInt16LE(32, entry + 6);
    header.writeUInt32LE(images[index].length, entry + 8);
    header.writeUInt32LE(offset, entry + 12);
    offset += images[index].length;
  });

  await mkdir(directory, { recursive: true });
  await writeFile(new URL('devflow.ico', directory), Buffer.concat([header, ...images]));
  await writeFile(new URL('devflow.png', directory), images.at(-1));
}
