import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';

const base = new URL(process.argv[2]);
assert.equal(base.hostname, '127.0.0.1', 'Run against the loopback address of a fresh offline instance.');

async function send(route, method = 'GET', body) {
  const response = await fetch(new URL(`api/numbering/${route}`, base), {
    method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    signal: AbortSignal.timeout(15000),
  });
  const result = await response.json();
  assert.ok(response.ok, `${method} ${route} returned ${response.status}: ${JSON.stringify(result)}`);
  return { status: response.status, result };
}

const context = await (await fetch(new URL('api/context', base))).json();
assert.equal(context.integration.mode, 'offline');
const responsible = context.user.id;
const state = (await send('state')).result;
assert.deepEqual(state.objects, [], 'Use a fresh offline test database.');
const { number: preview, token } = (await send('proposal', 'POST', { responsible_id: responsible })).result;
const drafts = ['Концепт павильона', 'Макет спортивного корпуса'].map(title => ({
  title, responsible_id: responsible, proposal_token: token, request_id: randomUUID(),
}));
const saved = await Promise.all(drafts.map(draft => send('objects', 'POST', draft)));
assert.deepEqual(saved.map(({ status }) => status), [201, 201]);
assert.deepEqual(saved.map(({ result }) => result.number).sort((a, b) => a - b), [preview, preview + 1]);

await send('settings', 'PUT', { scope: 'employee', start_number: 500, contract_format: 'disabled' });
const retries = await Promise.all(drafts.map(draft => send('objects', 'POST', draft)));
assert.deepEqual(retries, saved.map(({ result }) => ({ status: 200, result })));

const repeated = { ...drafts[0], title: 'Пробный цех', request_id: randomUUID() };
const duplicate = await Promise.all([send('objects', 'POST', repeated), send('objects', 'POST', repeated)]);
assert.deepEqual(duplicate.map(({ status }) => status).sort(), [200, 201]);
assert.deepEqual(duplicate[0].result, duplicate[1].result);
assert.equal((await send('state')).result.objects.length, 3);

console.log(`Параллельное создание: ${preview} и ${preview + 1}. Повтор после изменения правил: прежние карточки.`);
console.log(`Одновременный повтор одного запроса: одна карточка № ${duplicate[0].result.number}.`);
