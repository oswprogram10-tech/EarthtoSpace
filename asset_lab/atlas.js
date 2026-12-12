import * as T from "three";
import data from "./swatches.json" with { type: "json" };
const decode = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
export const png = decode(data.png);
export function texture() {
  const bytes = new Uint8Array(48 * 48 * 4);
  decode(data.raw).forEach((v, i) => bytes.set([v, v, v, 255], 4 * i));
  const map = new T.DataTexture(bytes, 48, 48);
  map.colorSpace = T.SRGBColorSpace;
  map.magFilter = map.minFilter = T.LinearFilter;
  map.needsUpdate = true;
  return map;
}
// Keep the encoded PNG identical in browser and Node, without a canvas dependency.
export function atlasPlugin(writer) {
  return {
    afterParse() {
      const json = writer.json;
      if (!json.materials?.length) return;
      const view = {
        buffer: 0,
        byteLength: png.length,
        byteOffset: writer.byteOffset,
      };
      const aligned = new Uint8Array(Math.ceil(png.length / 4) * 4);
      aligned.set(png);
      view.buffer = writer.processBuffer(aligned.buffer);
      writer.byteOffset += aligned.length;
      json.images = [
        {
          name: "ets.detail",
          mimeType: "image/png",
          bufferView: json.bufferViews.push(view) - 1,
        },
      ];
      json.samplers = [
        { minFilter: 9729, magFilter: 9729, wrapS: 33071, wrapT: 33071 },
      ];
      json.textures = [{ source: 0, sampler: 0 }];
      for (let mat of json.materials)
        mat.pbrMetallicRoughness.baseColorTexture = { index: 0 };
    },
  };
}
