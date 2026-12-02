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

export async function loadProjects(integration, page = 1, fetcher = fetch) {
  if (integration?.mode !== 'connected' || integration.available !== true)
    throw new Error('Проекты доступны после подключения к GIP VISION.');
  const result = await request(`api/numbering/projects/${page}`, {}, fetcher);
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
