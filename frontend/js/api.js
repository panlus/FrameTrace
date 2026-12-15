export class ApiError extends Error {
  constructor(message, code, status) { super(message); this.name = 'ApiError'; this.code = code; this.status = status; }
}

export async function request(path, { method = 'GET', body, signal } = {}) {
  let response;
  try {
    response = await fetch(path, { method, signal, cache: 'no-store', headers: body === undefined ? {} : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError('无法连接本地服务。请确认 FrameTrace 启动窗口仍在运行。', 'CONNECTION_ERROR', 0);
  }
  let data;
  try { data = await response.json(); }
  catch { throw new ApiError('服务返回了无法读取的响应，请重试。', 'INVALID_RESPONSE', response.status); }
  if (!response.ok) throw new ApiError(data.error?.message || '操作未完成，请重试。', data.error?.code || 'REQUEST_ERROR', response.status);
  return data;
}

export const api = {
  health: () => request('/api/health'),
  library: (query = '', source = 'all', signal, folder = 'all', tag = '') => request(`/api/library?${new URLSearchParams({ q: query, source, folder, tag })}`, { signal }),
  bookmark: id => request(`/api/library/${encodeURIComponent(id)}`),
  discover: (query, source, signal) => request(`/api/discover?${new URLSearchParams({ q: query, source })}`, { signal }),
  save: video => request('/api/library', { method: 'POST', body: video }),
  update: (id, values) => request(`/api/library/${encodeURIComponent(id)}`, { method: 'PATCH', body: values }),
  remove: id => request(`/api/library/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  download: url => request('/api/downloads', { method: 'POST', body: { url } }),
  tasks: () => request('/api/downloads'),
  folders: () => request('/api/folders'),
  tags: () => request('/api/tags'),
  createFolder: (name, attributes = {}) => request('/api/folders', { method: 'POST', body: { name, ...attributes } }),
  renameFolder: (id, name, attributes = {}) => request(`/api/folders/${encodeURIComponent(id)}`, { method: 'PATCH', body: { name, ...attributes } }),
  deleteFolder: id => request(`/api/folders/${encodeURIComponent(id)}`, { method: 'DELETE' }),
};
