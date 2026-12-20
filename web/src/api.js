export const IS_DEMO = __DEMO_MODE__;
export const resetDemo = async () => {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    m.resetDemoState();
  }
};
export const list = value => Array.isArray(value) ? value : (value?.items || value?.data || []);
export const enc = value => encodeURIComponent(value);
export async function api(path, options = {}) {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    return m.demoApi(path, options);
  }
  const controller=path==='/api/runtime'?new AbortController():null;
  const timer=controller?setTimeout(()=>controller.abort(),20000):null;
  try {
  let response;
  try { response = await fetch(path, {credentials:'include',...(controller?{signal:controller.signal}:{}),...options,headers:{...(options.body && !(options.body instanceof FormData) ? {'Content-Type':'application/json'} : {}),...options.headers}}); }
  catch { throw new Error('无法连接后端，请检查网络与服务状态。'); }
  const isJson = response.headers.get('content-type')?.includes('application/json');
  const data = response.status === 204 ? null : isJson ? await response.json() : await response.text();
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event('studio:unauthorized'));
    const detail = data?.detail ?? data?.error?.message ?? data?.message;
    throw new Error(typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `请求失败（HTTP ${response.status}）${typeof data==='string' && data.length<200 ? '：'+data : ''}`);
  }
  if (!isJson && response.status!==204) throw new Error('后端返回了非 JSON 内容，请检查 API 代理配置。');
  return data;
  } finally { if(timer)clearTimeout(timer); }
}
export const post = (path,body={}) => api(path,{method:'POST',body:JSON.stringify(body)});
export const put = (path,body={}) => api(path,{method:'PUT',body:JSON.stringify(body)});
export const patch = (path,body) => api(path,{method:'PATCH',body:JSON.stringify(body)});
export const remove = path => api(path,{method:'DELETE'});
export const switchGpuWorkload = (target, payload = {}) => post('/api/gpu/switch', { target, ...payload });
export const getCuBudget = () => api('/api/cu/budget');
export const updateCuBudget = (payload = {}) => put('/api/cu/budget', payload);
export const getQuickStartStatus = () => api('/api/quickstart/status');
export const getQuickStartRecipes = () => api('/api/quickstart/recipes');
export const runQuickStartPreflight = (payload = {}) => post('/api/quickstart/preflight', payload);
export async function upload(file) {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    return m.demoUpload(file);
  }
  const body=new FormData();body.append('file',file);return api('/api/uploads',{method:'POST',body});
}
function readBlobAsBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('读取下载文件数据失败'));
    reader.onload = () => {
      const result = String(reader.result || '');
      const comma = result.indexOf(',');
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.readAsDataURL(blob);
  });
}

export async function saveBlobDownload(blob, name = 'drawing-studio.png') {
  const filename = name || 'drawing-studio.png';
  const bridge = typeof window !== 'undefined' ? window.DrawingStudioAndroid : null;
  if (bridge && typeof bridge.saveBase64File === 'function') {
    const base64 = await readBlobAsBase64(blob);
    const mimeType = blob.type || 'application/octet-stream';
    const chunkSize = 262144;
    if (base64.length > chunkSize && typeof bridge.beginSaveFile === 'function' && typeof bridge.appendSaveFileChunk === 'function' && typeof bridge.finishSaveFile === 'function') {
      const transferId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const ok = bridge.beginSaveFile(transferId, filename, mimeType);
      if (ok !== false) {
        for (let i = 0; i < base64.length; i += chunkSize) {
          bridge.appendSaveFileChunk(transferId, base64.slice(i, i + chunkSize));
        }
        bridge.finishSaveFile(transferId);
        return;
      }
    }
    bridge.saveBase64File(base64, filename, mimeType);
    return;
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

export async function download(path, name) {
  if (__DEMO_MODE__) {
    const m = await import('./demoApi.js');
    return m.demoDownload(path, name);
  }
  const response = await fetch(path, { credentials: 'include' });
  if (!response.ok) {
    let detail;
    try { detail = (await response.json()).detail; } catch {}
    throw new Error(detail || `下载失败（HTTP ${response.status}）`);
  }
  await saveBlobDownload(await response.blob(), name || 'drawing-studio.png');
}
