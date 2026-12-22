// Local OPFS model cache. Trust is established by an independently obtained pinned manifest.
// A cache hit is rehashed before use. File names derive exclusively from validated hashes.
import {verifyModelManifest,verifyModelBytes} from './model-router.mjs';
const MAX=500000000, MAX_ENTRIES=12;
const files=m=>({model:m.sha256+'.gguf',manifest:m.sha256+'.json'});
async function dir(root){const r=root??await navigator.storage.getDirectory();return r.getDirectoryHandle('onmykey-models-v1',{create:true})}
async function write(d,name,content){const f=await d.getFileHandle(name,{create:true}),w=await f.createWritable();try{await w.write(content);await w.close()}catch(e){try{await w.abort()}catch{}throw e}}
async function get(d,name){return (await d.getFileHandle(name)).getFile()}
export async function listModels(root){const d=await dir(root),out=[];for await(const [name,handle] of d.entries()){if(out.length>=MAX_ENTRIES)break;if(handle.kind!=='file'||!/^[a-f0-9]{64}\.json$/.test(name))continue;try{const file=await handle.getFile();if(file.size>65536)continue;const m=verifyModelManifest(JSON.parse(await file.text()));if(files(m).manifest!==name)continue;const data=await get(d,files(m).model);if(data.size===m.size)out.push(m)}catch{}}return out.sort((a,b)=>a.id.localeCompare(b.id)||a.sha256.localeCompare(b.sha256))}
export async function cacheModel(manifest,bytes,root){const m=verifyModelManifest(manifest);await verifyModelBytes(m,bytes);const d=await dir(root),p=files(m);const existing=await listModels(root);if(existing.length>=MAX_ENTRIES&&!existing.some(x=>x.sha256===m.sha256))throw Error('Limit cache modeli; usuń nieużywany model');
 // The manifest is the commit marker and is written only after the model. The same hash always refers to the same bytes.
 try{await write(d,p.model,bytes);await write(d,p.manifest,JSON.stringify(m))}catch(e){try{await d.removeEntry(p.manifest)}catch{}try{await d.removeEntry(p.model)}catch{}throw e}return m}
export async function readModel(manifest,root){const m=verifyModelManifest(manifest),d=await dir(root),p=files(m);const file=await get(d,p.model);if(file.size!==m.size||file.size>MAX)throw Error('Cached GGUF size mismatch');return verifyModelBytes(m,new Uint8Array(await file.arrayBuffer()))}
export async function deleteModel(manifest,root){const m=verifyModelManifest(manifest),d=await dir(root),p=files(m);for(const n of [p.manifest,p.model]){try{await d.removeEntry(n)}catch(e){if(e.name!=='NotFoundError')throw e}}}
