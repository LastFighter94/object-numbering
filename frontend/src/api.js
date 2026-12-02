export async function request(route, options = {}, fetcher = fetch) {
  // Relative paths preserve the platform launch prefix and work in an opaque iframe.
  if (!/^api\/[a-zA-Z0-9/_-]+$/.test(route)) throw new Error('Некорректный адрес операции.');
  let response;
  try {
    response = await fetcher(route, {
      ...options,
      credentials: 'omit',
      redirect: 'error',
      headers: { 'Content-Type': 'application/json', ...options.headers },
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error('Не удалось связаться с приложением. Проверьте подключение и повторите действие.');
  }
  let result;
  try { result = response.status === 204 ? null : await response.json(); }
  catch { throw new Error('Приложение временно недоступно. Повторите действие.'); }
  if (!response.ok) throw new Error(typeof result?.detail === 'string' ? result.detail : 'Не удалось выполнить действие.');
  return result;
}

export async function loadProjects(integration, fetcher = fetch, route = 'api/projects') {
  if (integration?.mode !== 'connected' || integration.available !== true)
    throw new Error('Проекты доступны после подключения к GIP VISION.');
  const result = await request(route, {}, fetcher);
  // PublicV2ProjectListSerializer / PublicV2ProjectSerializer from the public schema:
  // count, page, page_size, results[{id, project_name, ...}]. Do not guess another envelope.
  if (!result || !Number.isInteger(result.count) || result.count < 0
      || !Number.isInteger(result.page) || result.page < 1
      || !Number.isInteger(result.page_size) || result.page_size < 1
      || !Array.isArray(result.results)
      || result.results.some(item => !item || typeof item.id !== 'string' || !item.id || typeof item.project_name !== 'string'))
    throw new Error('Не удалось прочитать проекты. Повторите загрузку.');
  return result;
}

async function fileRequest(route, options, fetcher) {
  if (!/^api\/files(?:\/[a-f0-9]{32}\/download)?$/.test(route)) throw new Error('Некорректный адрес файла.');
  let response;
  try { response = await fetcher(route, { ...options, credentials: 'omit', redirect: 'error' }); }
  catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error('Не удалось связаться с приложением. Повторите действие.');
  }
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new Error(typeof result?.detail === 'string' ? result.detail : 'Не удалось выполнить действие с файлом.');
  }
  return response;
}

export async function uploadFile(file, fetcher = fetch) {
  const body = new FormData();
  body.append('file', file);
  // The browser adds the multipart boundary. This is separate from the JSON API helper.
  const response = await fileRequest('api/files', { method: 'POST', body }, fetcher);
  return response.json();
}

export async function downloadFile(file, fetcher = fetch) {
  if (!file || !/^[a-f0-9]{32}$/.test(file.id)) throw new Error('Некорректный адрес файла.');
  const response = await fileRequest(`api/files/${file.id}/download`, {}, fetcher);
  const name = String(file.name || 'download').replaceAll('\\', '/').split('/').pop()
    .replace(/[\p{Cc}\p{Cf}]/gu, '').trim() || 'download';
  return { blob: await response.blob(), name };
}
