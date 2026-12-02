import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { loadProjects, request } from './api.js';
import './style.css';

const formats = {
  disabled: 'Выключена', object: 'Объект', executor: 'Объект — исполнитель',
  work: 'Объект — работы', both: 'Объект — исполнитель — работы',
};
const codeLabels = { executor: 'Код исполнителя', work: 'Код работ' };
const formatCodes = { object: [], executor: ['executor'], work: ['work'], both: ['executor', 'work'] };
const send = (route, method, data) => request(`api/numbering/${route}`, { method, body: JSON.stringify(data) });

function requestId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef(false);
  async function run(action) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError('');
    try { await action(); }
    catch (problem) { setError(problem.message); }
    finally { pending.current = false; setBusy(false); }
  }
  return { busy, error, run };
}

function ErrorMessage({ message }) {
  return message ? <p className="alert" role="alert">{message}</p> : null;
}

function SelectField({ label, children, ...props }) {
  return <label>{label}<select {...props}>{children}</select></label>;
}

function ProjectPicker({ integration, project, setProject }) {
  const [result, setResult] = useState(null);
  const [choice, setChoice] = useState('');
  const action = useAction();
  const load = page => action.run(async () => {
    const data = await loadProjects(integration, fetch, `api/numbering/projects/${page}`);
    setResult(data);
    setChoice('');
  });
  return <details>
    <summary>Привязка проекта GIP VISION</summary>
    {project && <div className="toolbar">
      <span>{project.project_name}</span>
      <button type="button" className="secondary" onClick={() => { setChoice(''); setProject(null); }}>Снять привязку</button>
    </div>}
    {integration.available ? <>
      <button type="button" className="secondary" disabled={action.busy} onClick={() => load(1)}>
        {action.busy ? 'Загрузка…' : 'Загрузить мои проекты'}
      </button>
      {result && <div className="toolbar">
        {result.results.length ? <SelectField label="Проект" value={choice} onChange={event => {
          const id = event.target.value;
          setChoice(id);
          if (id) setProject(result.results.find(item => item.id === id));
        }}>
          <option value="">Выберите проект</option>
          {result.results.map(item => <option key={item.id} value={item.id}>{item.project_name}</option>)}
        </SelectField> : <p>Доступных проектов нет.</p>}
        {result.page > 1 && <button type="button" className="secondary" disabled={action.busy}
          onClick={() => load(result.page - 1)}>Назад</button>}
        {result.page * result.page_size < result.count && <button type="button" className="secondary"
          disabled={action.busy} onClick={() => load(result.page + 1)}>Далее</button>}
      </div>}
    </> : <p>Проекты доступны при подключении к GIP VISION.</p>}
    <ErrorMessage message={action.error} />
  </details>;
}

function ObjectForm({ employees, integration, onSaved, onClose }) {
  const [title, setTitle] = useState('');
  const [responsible, setResponsible] = useState(employees.length === 1 ? String(employees[0].id) : '');
  const [proposal, setProposal] = useState(null);
  const [proposalError, setProposalError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [project, setProject] = useState(null);
  const key = useRef(null);
  const titleField = useRef(null);
  const action = useAction();

  useEffect(() => { titleField.current?.focus(); }, []);
  useEffect(() => {
    if (responsible === '') return;
    let active = true;
    send('proposal', 'POST', { responsible_id: Number(responsible) }).then(data => {
      if (active) setProposal({ responsible, number: data.number, token: data.token });
    }).catch(error => {
      if (active) setProposalError(error.message);
    });
    return () => { active = false; };
  }, [responsible, attempt]);

  const number = proposal?.responsible === responsible ? proposal.number : null;
  return <form className="entry" onSubmit={event => {
    event.preventDefault();
    key.current ??= requestId();
    action.run(async () => {
      const item = await send('objects', 'POST', { title, responsible_id: Number(responsible),
        proposal_token: proposal?.token, project_id: project?.id ?? null, request_id: key.current });
      onSaved(`Объект № ${item.number} сохранён.`);
    });
  }}>
    <h3>Новый объект</h3>
    <fieldset disabled={action.busy}>
      <div className="fields">
        <label>Название<input ref={titleField} value={title} onChange={event => setTitle(event.target.value)} required maxLength={200} /></label>
        <SelectField label="Ответственный" value={responsible} required onChange={event => {
          setProposal(null);
          setProposalError('');
          setResponsible(event.target.value);
        }}>
          <option value="">Выберите сотрудника</option>
          {employees.map(person => <option value={person.id} key={person.id}>{person.name}</option>)}
        </SelectField>
        <label>Номер<input readOnly value={number ?? ''} placeholder={responsible && !proposalError ? 'Расчёт…' : '—'} /></label>
      </div>
      {proposalError && <>
        <ErrorMessage message={proposalError} />
        <button type="button" className="secondary" onClick={() => {
          setProposalError('');
          setAttempt(attempt + 1);
        }}>Повторить расчёт</button>
      </>}
      <ProjectPicker integration={integration} project={project} setProject={setProject} />
      <div className="toolbar">
        <button disabled={number === null}>{action.busy ? 'Сохранение…' : 'Сохранить объект'}</button>
        <button className="secondary" type="button" onClick={onClose}>Отмена</button>
      </div>
    </fieldset>
    <ErrorMessage message={action.error} />
  </form>;
}

function ContractForm({ state, onSaved, onClose }) {
  const [object, setObject] = useState('');
  const [selected, setSelected] = useState({});
  const titleField = useRef(null);
  const key = useRef(null);
  const action = useAction();
  const kinds = formatCodes[state.settings.contract_format] || [];
  const obj = state.objects.find(item => String(item.id) === object);
  const codeValues = kinds.map(kind => state.codes.find(code => code.id === Number(selected[kind]))?.code);
  const preview = obj && codeValues.every(Boolean) ? [obj.number, ...codeValues].join('-') : '';
  useEffect(() => { titleField.current?.focus(); }, []);
  return <form className="entry" onSubmit={event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    key.current ??= requestId();
    action.run(async () => {
      const item = await send('contracts', 'POST', { title: data.get('title'), object_id: Number(object),
        ...Object.fromEntries(kinds.map(kind => [`${kind}_id`, Number(selected[kind])])), request_id: key.current });
      onSaved(`Договор № ${item.number} сохранён.`);
    });
  }}>
    <h3>Новый договор</h3>
    <fieldset disabled={action.busy}>
      <div className="fields">
        <label>Название<input name="title" ref={titleField} required maxLength={200} /></label>
        <SelectField label="Объект" required value={object} onChange={event => setObject(event.target.value)}>
          <option value="">Выберите объект</option>
          {state.objects.map(item => <option value={item.id} key={item.id}>{item.number} · {item.title}</option>)}
        </SelectField>
        {kinds.map(kind => <SelectField key={kind} label={codeLabels[kind]} value={selected[kind] || ''} required
          onChange={event => setSelected({ ...selected, [kind]: event.target.value })}>
          <option value="">Выберите значение</option>
          {state.codes.filter(code => code.kind === kind).map(code =>
            <option value={code.id} key={code.id}>{code.code} · {code.name}</option>)}
        </SelectField>)}
        <label>Номер<input readOnly value={preview} placeholder="—" /></label>
      </div>
      {kinds.filter(kind => !state.codes.some(code => code.kind === kind)).map(kind =>
        <p className="muted" key={kind}>Справочник «{codeLabels[kind]}» пуст. Обратитесь к администратору компании.</p>)}
      <div className="toolbar">
        <button>{action.busy ? 'Сохранение…' : 'Сохранить договор'}</button>
        <button className="secondary" type="button" onClick={onClose}>Отмена</button>
      </div>
    </fieldset>
    <ErrorMessage message={action.error} />
  </form>;
}

function Rules({ settings, refresh }) {
  const action = useAction();
  return <form className="entry" onSubmit={event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    action.run(async () => {
      await send('settings', 'PUT', { scope: data.get('scope'), start_number: Number(data.get('start_number')),
        contract_format: data.get('contract_format') });
      await refresh('Правила сохранены.');
    });
  }}>
    <h3>Правила нумерации</h3>
    <fieldset disabled={action.busy}>
      <div className="fields">
        <SelectField label="Открытые объекты для расчёта" name="scope" defaultValue={settings.scope}>
          <option value="company">Вся компания</option><option value="employee">Выбранный ответственный</option>
        </SelectField>
        <label>Начальный номер<input name="start_number" type="number" min="1" max="999999999999"
          defaultValue={settings.start_number} required /></label>
        <SelectField label="Нумерация договоров" name="contract_format" defaultValue={settings.contract_format}>
          {Object.entries(formats).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
        </SelectField>
      </div>
      <button>Сохранить правила</button>
    </fieldset>
    <ErrorMessage message={action.error} />
  </form>;
}

function Directory({ kind, codes, refresh }) {
  const action = useAction();
  const [editing, setEditing] = useState(null);
  return <section className="entry">
    <h3>{codeLabels[kind]}</h3>
    <form key={editing?.id || 'new'} onSubmit={event => {
      event.preventDefault();
      const form = event.currentTarget;
      const data = new FormData(form);
      action.run(async () => {
        await send(editing ? `codes/${editing.id}` : 'codes', editing ? 'PUT' : 'POST',
          { kind, name: data.get('name'), code: data.get('code') });
        form.reset();
        setEditing(null);
        await refresh('Код сохранён.');
      });
    }}>
      <fieldset disabled={action.busy}>
        <div className="fields">
          <label>Название<input name="name" required maxLength={100} defaultValue={editing?.name} /></label>
          <label>Код<input name="code" required maxLength={20} defaultValue={editing?.code} /></label>
        </div>
        <div className="toolbar">
          <button>{editing ? 'Сохранить код' : 'Добавить код'}</button>
          {editing && <button type="button" className="secondary" onClick={() => setEditing(null)}>Отмена</button>}
        </div>
      </fieldset>
    </form>
    <ErrorMessage message={action.error} />
    {codes.length > 0 && <ul className="code-list">{codes.map(code => <li key={code.id}>
      <span><strong>{code.code}</strong> · {code.name}</span>
      <div className="toolbar">
        <button type="button" className="secondary" disabled={action.busy} onClick={() => setEditing(code)}>Изменить</button>
        <button type="button" className="secondary" disabled={action.busy} onClick={() => action.run(async () => {
          await send(`codes/${code.id}`, 'DELETE');
          if (editing?.id === code.id) setEditing(null);
          await refresh('Код удалён.');
        })}>Удалить</button>
      </div>
    </li>)}</ul>}
  </section>;
}

function Import({ employees, refresh }) {
  const action = useAction();
  return <form className="entry" onSubmit={event => {
    event.preventDefault();
    const form = event.currentTarget;
    const file = form.elements.csv.files[0];
    action.run(async () => {
      if (!file || file.size > 2_000_000) throw new Error('Выберите CSV размером до 2 МБ.');
      const result = await send('import', 'POST', { csv: await file.text() });
      form.reset();
      await refresh(`Загружено объектов: ${result.imported}.`);
    });
  }}>
    <h3>Первоначальная загрузка</h3>
    <p className="muted">CSV в UTF-8. Заголовок <code>number;title;responsible_id;status</code>. Статусы <code>open</code> и <code>closed</code>.</p>
    {employees.length > 0 && <details><summary>ID сотрудников для CSV</summary>
      <ul>{employees.map(person => <li key={person.id}>{person.id} · {person.name}</li>)}</ul>
    </details>}
    <fieldset disabled={action.busy}>
      <div className="toolbar">
        <label>Файл реестра<input name="csv" type="file" accept=".csv,text/csv" required /></label>
        <button>{action.busy ? 'Загрузка…' : 'Загрузить CSV'}</button>
      </div>
    </fieldset>
    <ErrorMessage message={action.error} />
  </form>;
}

function ObjectTable({ state, refresh }) {
  const action = useAction();
  const names = new Map(state.employees.map(person => [person.id, person.name]));
  if (!state.objects.length) return <p className="empty">В реестре пока нет доступных объектов.</p>;
  return <>
    <ErrorMessage message={action.error} />
    <div className="table-scroll"><table>
      <thead><tr><th>Номер</th><th>Объект</th><th>Ответственный</th><th>Статус</th><th><span className="sr-only">Действие</span></th></tr></thead>
      <tbody>{state.objects.map(item => <tr key={item.id}>
        <td className="number">{item.number}</td>
        <td>{item.title}{item.project_id && <small title={item.project_id}>Проект GIP VISION привязан</small>}</td>
        <td>{names.get(item.responsible_id) || `ID ${item.responsible_id}`}</td>
        <td><span className={`status ${item.status}`}>{item.status === 'open' ? 'Открыт' : 'Закрыт'}</span></td>
        <td><button className="secondary" disabled={action.busy} onClick={() => action.run(async () => {
          const status = item.status === 'open' ? 'closed' : 'open';
          await send(`objects/${item.id}`, 'PATCH', { status });
          await refresh(status === 'open' ? 'Объект открыт.' : 'Объект закрыт.');
        })}>{item.status === 'open' ? 'Закрыть' : 'Открыть'}</button></td>
      </tr>)}</tbody>
    </table></div>
  </>;
}

function App() {
  const [context, setContext] = useState(null);
  const [state, setState] = useState(null);
  const [tab, setTab] = useState('objects');
  const [form, setForm] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  async function load() {
    setError('');
    try {
      const [profile, registry] = await Promise.all([request('api/context'), request('api/numbering/state')]);
      setContext(profile);
      setState(registry);
    } catch (problem) { setError(problem.message); }
  }

  async function refresh(success) {
    setMessage(success);
    setError('');
    try { setState(await request('api/numbering/state')); }
    catch (problem) { setError(`Не удалось обновить реестр. ${problem.message}`); }
  }
  useEffect(() => { load(); }, []);

  const onSaved = success => {
    setForm('');
    refresh(success);
  };
  return <main className="shell">
    <header>
      <div className="topline"><span className="brand">GIP VISION</span>
        {context && <span className="muted">{context.integration.available
          ? context.user.display_name || context.user.name
          : 'Автономный режим'}</span>}
      </div>
      <h1>Объекты и договоры</h1>
    </header>
    <ErrorMessage message={error} />
    {error && <button className="secondary" onClick={load}>Обновить реестр</button>}
    {!state && !error && <p role="status">Загрузка реестра…</p>}
    {state && <>
      <nav aria-label="Разделы реестра">
        {[['objects', 'Объекты'], ['contracts', 'Договоры'], ...(state.admin ? [['settings', 'Настройки']] : [])]
          .map(([id, label]) => <button key={id} aria-current={tab === id ? 'page' : undefined}
            onClick={() => { setTab(id); setForm(''); setMessage(''); }}>{label}</button>)}
      </nav>
      <p className="feedback" role="status">{message}</p>
      <ErrorMessage message={state.roster_error} />
      {tab === 'objects' && <section className="panel" aria-labelledby="objects-heading">
        <div className="heading"><h2 id="objects-heading">Реестр объектов</h2>
          {!form && <button disabled={!state.employees.length} onClick={() => { setForm('object'); setMessage(''); }}>
            Создать объект
          </button>}
        </div>
        {form === 'object' && <ObjectForm employees={state.employees} integration={context.integration}
          onSaved={onSaved} onClose={() => setForm('')} />}
        <ObjectTable state={state} refresh={refresh} />
      </section>}
      {tab === 'contracts' && <section className="panel" aria-labelledby="contracts-heading">
        <div className="heading"><h2 id="contracts-heading">Реестр договоров</h2>
          {!form && state.settings.contract_format !== 'disabled' && <button disabled={!state.objects.length}
            onClick={() => { setForm('contract'); setMessage(''); }}>Зарегистрировать договор</button>}
        </div>
        {state.settings.contract_format === 'disabled' && <p className="muted">Нумерация договоров выключена.</p>}
        {form === 'contract' && <ContractForm state={state} onSaved={onSaved} onClose={() => setForm('')} />}
        {!state.contracts.length ? <p className="empty">В реестре пока нет доступных договоров.</p> :
          <div className="table-scroll"><table>
            <thead><tr><th>Номер</th><th>Договор</th><th>Объект</th></tr></thead>
            <tbody>{state.contracts.map(item => {
              const obj = state.objects.find(record => record.id === item.object_id);
              return <tr key={item.id}><td className="number">{item.number}</td><td>{item.title}</td>
                <td>{obj && `${obj.number} · ${obj.title}`}</td></tr>;
            })}</tbody>
          </table></div>}
      </section>}
      {tab === 'settings' && state.admin && <section className="panel" aria-labelledby="settings-heading">
        <div className="heading"><h2 id="settings-heading">Настройки компании</h2></div>
        <Rules settings={state.settings} refresh={refresh} />
        {Object.keys(codeLabels).map(kind => <Directory key={kind} kind={kind}
          codes={state.codes.filter(code => code.kind === kind)} refresh={refresh} />)}
        <Import employees={state.employees} refresh={refresh} />
      </section>}
    </>}
  </main>;
}

createRoot(document.getElementById('root')).render(<App />);
