import test from 'node:test';
import assert from 'node:assert/strict';
import { request, loadProjects, uploadFile, downloadFile } from '../src/api.js';

test('all app calls retain the plugin path and omit browser credentials', async () => {
  const fetcher = async (route, options) => {
    assert.equal(route, 'api/notes');
    assert.equal(options.credentials, 'omit');
    assert.equal(options.redirect, 'error');
    return Response.json({ items: [{ id: 1 }] });
  };
  assert.deepEqual(await request('api/notes', { credentials: 'include', redirect: 'follow' }, fetcher), { items: [{ id: 1 }] });
  for (const route of ['/api/notes', 'https://example.test/api/notes', 'api/../other']) await assert.rejects(request(route, {}, fetcher));
});

test('delete accepts an empty success and API errors are visible', async () => {
  assert.equal(await request('api/notes/1', {}, async () => new Response(null, { status: 204 })), null);
  await assert.rejects(request('api/notes/1', {}, async () => Response.json({ detail: 'Нет доступа' }, { status: 403 })), /Нет доступа/);
  await assert.rejects(request('api/notes/1', {}, async () => new Response('<html>Unavailable</html>', { status: 502 })), /временно недоступно/);
});

test('network errors and structured server errors remain readable', async () => {
  await assert.rejects(request('api/notes', {}, async () => { throw new TypeError('Failed to fetch'); }), /Не удалось связаться с приложением/);
  await assert.rejects(request('api/notes', {}, async () => Response.json({ detail: { internal: 'unexpected' } }, { status: 500 })), /Не удалось выполнить действие/);
});

test('checklist updates preserve false and the relative PATCH request', async () => {
  const note = { id: 7, body: 'Согласовать план', completed: false, author_id: 3, author_name: 'Анна', created_at: '2026-11-08T12:00:00+00:00' };
  const result = await request('api/notes/7', { method: 'PATCH', body: JSON.stringify({ completed: false }) }, async (route, options) => {
    assert.equal(route, 'api/notes/7'); assert.equal(options.method, 'PATCH');
    assert.deepEqual(JSON.parse(options.body), { completed: false });
    assert.equal(options.credentials, 'omit');
    return Response.json(note);
  });
  assert.deepEqual(result, note);
});

test('offline and unavailable integration never request projects', async () => {
  let calls = 0;
  const fetcher = async () => { calls++; throw new Error('Must not call GIP VISION'); };
  for (const integration of [undefined, { available: false, mode: 'offline' }, { available: true, mode: 'offline' }, { available: false, mode: 'connected' }])
    await assert.rejects(loadProjects(integration, fetcher), /после подключения/);
  assert.equal(calls, 0);
});

test('projects use the actual public paginated schema and malformed responses are not treated as empty', async () => {
  const integration = { available: true, mode: 'connected' };
  const page = { count: 1, page: 1, page_size: 20, results: [{ id: 'project-uuid', project_name: 'Командный проект' }] };
  assert.deepEqual(await loadProjects(integration, async (route, options) => {
    assert.equal(route, 'api/projects'); assert.equal(options.credentials, 'omit'); return Response.json(page);
  }), page);
  const empty = { count: 0, page: 1, page_size: 20, results: [] };
  assert.deepEqual(await loadProjects(integration, async () => Response.json(empty)), empty);
  for (const invalid of [[], { items: [] }, { projects: [] }, { ...page, results: [{ id: 'project-uuid' }] }, { ...page, count: '1' }])
    await assert.rejects(loadProjects(integration, async () => Response.json(invalid)), /Не удалось прочитать проекты/);
});

test('file upload preserves multipart boundaries, bytes and relative authenticated context', async () => {
  const content = new File([new Uint8Array([0, 255, 10])], 'План.bin');
  const item = { id: 'a'.repeat(32), name: content.name, size: 3 };
  assert.deepEqual(await uploadFile(content, async (route, options) => {
    assert.equal(route, 'api/files');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'omit');
    assert.equal(options.redirect, 'error');
    assert.equal(options.headers, undefined);
    assert.ok(options.body instanceof FormData);
    assert.equal(options.body.get('file').name, 'План.bin');
    assert.deepEqual(new Uint8Array(await options.body.get('file').arrayBuffer()), new Uint8Array([0, 255, 10]));
    return Response.json(item, { status: 201 });
  }), item);
});

test('binary download keeps bytes, safe display filename and blocks external paths', async () => {
  const result = await downloadFile({ id: 'a'.repeat(32), name: '../folder\\План\r\n.bin' }, async (route, options) => {
    assert.equal(route, `api/files/${'a'.repeat(32)}/download`);
    assert.equal(options.credentials, 'omit');
    assert.equal(options.redirect, 'error');
    return new Response(new Uint8Array([0, 255, 42]), { headers: { 'Content-Type': 'application/octet-stream' } });
  });
  assert.equal(result.name, 'План.bin');
  assert.deepEqual(new Uint8Array(await result.blob.arrayBuffer()), new Uint8Array([0, 255, 42]));
  for (const id of ['../secret', 'https://example.test', 'a'.repeat(33), ''])
    await assert.rejects(downloadFile({ id }), /Некорректный адрес/);
  await assert.rejects(downloadFile({ id: 'a'.repeat(32) }, async () => Response.json({ detail: 'Файл не найден.' }, { status: 404 })), /Файл не найден/);
  await assert.rejects(uploadFile(new File(['x'], 'x'), async () => new Response('Unavailable', { status: 502 })), /Не удалось выполнить действие/);
});
