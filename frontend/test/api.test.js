import test from 'node:test';
import assert from 'node:assert/strict';
import { request, loadProjects } from '../src/api.js';

test('all app calls retain the plugin path and omit browser credentials', async () => {
  const fetcher = async (route, options) => {
    assert.equal(route, 'api/numbering/state');
    assert.equal(options.credentials, 'omit');
    assert.equal(options.redirect, 'error');
    return Response.json({ items: [{ id: 1 }] });
  };
  assert.deepEqual(await request('api/numbering/state', { credentials: 'include', redirect: 'follow' }, fetcher), { items: [{ id: 1 }] });
  for (const route of ['/api/numbering/state', 'https://example.test/api/numbering/state', 'api/../other']) await assert.rejects(request(route, {}, fetcher));
});

test('delete accepts an empty success and API errors are visible', async () => {
  assert.equal(await request('api/numbering/codes/1', { method: 'DELETE' }, async () => new Response(null, { status: 204 })), null);
  await assert.rejects(request('api/numbering/codes/1', {}, async () => Response.json({ detail: 'Нет доступа' }, { status: 403 })), /Нет доступа/);
  await assert.rejects(request('api/numbering/codes/1', {}, async () => new Response('<html>Unavailable</html>', { status: 502 })), /временно недоступно/);
});

test('network errors and structured server errors remain readable', async () => {
  await assert.rejects(request('api/numbering/state', {}, async () => { throw new TypeError('Failed to fetch'); }), /Не удалось связаться с приложением/);
  await assert.rejects(request('api/numbering/state', {}, async () => Response.json({ detail: { internal: 'unexpected' } }, { status: 500 })), /Не удалось выполнить действие/);
});

test('object updates preserve the status and the relative PATCH request', async () => {
  const object = { id: 7, title: 'Павильон', number: 106, status: 'closed', responsible_id: 3, project_id: null };
  const result = await request('api/numbering/objects/7', { method: 'PATCH', body: JSON.stringify({ status: 'closed' }) }, async (route, options) => {
    assert.equal(route, 'api/numbering/objects/7'); assert.equal(options.method, 'PATCH');
    assert.deepEqual(JSON.parse(options.body), { status: 'closed' });
    assert.equal(options.credentials, 'omit');
    return Response.json(object);
  });
  assert.deepEqual(result, object);
});

test('offline and unavailable integration never request projects', async () => {
  let calls = 0;
  const fetcher = async () => { calls++; throw new Error('Must not call GIP VISION'); };
  for (const integration of [undefined, { available: false, mode: 'offline' }, { available: true, mode: 'offline' }, { available: false, mode: 'connected' }])
    await assert.rejects(loadProjects(integration, 1, fetcher), /после подключения/);
  assert.equal(calls, 0);
});

test('projects use the actual public paginated schema and malformed responses are not treated as empty', async () => {
  const integration = { available: true, mode: 'connected' };
  const page = { count: 21, page: 2, page_size: 20, results: [{ id: 'project-uuid', project_name: 'Командный проект' }] };
  assert.deepEqual(await loadProjects(integration, 2, async (route, options) => {
    assert.equal(route, 'api/numbering/projects/2'); assert.equal(options.credentials, 'omit'); return Response.json(page);
  }), page);
  const empty = { count: 0, page: 1, page_size: 20, results: [] };
  assert.deepEqual(await loadProjects(integration, 1, async () => Response.json(empty)), empty);
  for (const invalid of [[], { items: [] }, { projects: [] }, { ...page, results: [{ id: 'project-uuid' }] }, { ...page, count: '1' }])
    await assert.rejects(loadProjects(integration, 1, async () => Response.json(invalid)), /Не удалось прочитать проекты/);
});
