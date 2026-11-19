// A meal photo, made small enough to sit in the queue.
//
// The camera button logs a meal as its time and its picture; the numbers come
// later from the photo batch on the laptop. Until the send button is pressed
// the picture lives in the queue, which is `localStorage` — five megabytes in
// all on iOS — so a 4000px phone photo (3–5 MB as base64) would fill it on its
// own. Shrunk to 1024px on the long edge it is about 100–200 KB, which is
// still plenty to tell rice from potatoes and to read a nutrition label.
//
// Canvas only, no imports, so the shell rule holds trivially.

/** The long edge, in pixels, a photo is shrunk to before it is queued. */
export const EDGE = 1024;

/** JPEG quality for the shrunk copy. */
export const QUALITY = 0.72;

/** The size a `width` × `height` picture is drawn at: the long edge at most
 *  `edge`, never enlarged, aspect kept. */
export function fitWithin(width, height, edge = EDGE) {
  const scale = Math.min(1, edge / Math.max(width, height));
  return { width: Math.round(width * scale), height: Math.round(height * scale) };
}

/** Load a picked file as something a canvas can draw. EXIF orientation is
 *  applied by the browser (`image-orientation: from-image` is the default). */
function load(file) {
  if (typeof createImageBitmap === "function") return createImageBitmap(file);
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("unreadable image")); };
    img.src = url;
  });
}

/** A picked photo as base64 JPEG (no `data:` prefix), at most `EDGE` px. */
export async function shrink(file) {
  const picture = await load(file);
  const { width, height } = fitWithin(picture.width, picture.height);
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  canvas.getContext("2d").drawImage(picture, 0, 0, width, height);
  picture.close?.();
  return canvas.toDataURL("image/jpeg", QUALITY).split(",", 2)[1];
}
