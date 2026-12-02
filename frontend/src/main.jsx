import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import { request, loadProjects } from './api';
import FilesPanel from './FilesPanel';

const FILTERS = [{ id: 'all', label: 'Все' }, { id: 'active', label: 'В работе' }, { id: 'done', label: 'Готово' }];
const dateFormat = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', year: 'numeric' });

function Icon({ name, className = '' }) {
  const paths = {
    check: <path d="m5 12 4 4L19 6" />,
    plus: <path d="M12 5v14M5 12h14" />,
    edit: <><path d="m15 5 4 4M5 19l4-1L20 7a2.8 2.8 0 0 0-4-4L5 14z" /><path d="M13 20h7" /></>,
    trash: <><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5" /></>,
    folder: <path d="M3 7V5h6l2 2h10v12H3z" />,
    list: <><path d="m4 7 1 1 2-3m-3 9 1 1 2-3M11 7h9M11 14h9M11 20h6" /></>,
    arrow: <path d="m9 5 7 7-7 7" />,
  };
  return <svg className={className} width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}

function NoteDate({ value }) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return <time dateTime={value} title={date.toLocaleString('ru')}>{dateFormat.format(date)}</time>;
}

function App() {
  const [context, setContext] = useState(null);
  const [notes, setNotes] = useState([]);
  const [body, setBody] = useState('');
  const [filter, setFilter] = useState('all');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(null);
  const [editing, setEditing] = useState(null);
  const [draft, setDraft] = useState('');
  const [projects, setProjects] = useState(null);
  const [projectLoading, setProjectLoading] = useState(false);
  const [projectError, setProjectError] = useState('');
  const loadingGeneration = useRef(0);
  const operationInFlight = useRef(false);
  const projectsInFlight = useRef(false);
  const addInput = useRef(null);
  const editInput = useRef(null);
  const editButtons = useRef(new Map());
  const filterButtons = useRef(new Map());
  const projectsButton = useRef(null);

  const user = context?.user;
  const offline = context?.integration?.mode === 'offline';
  const integrationAvailable = context?.integration?.available === true && !offline;
  const completed = notes.filter(note => note.completed).length;
  const visible = notes.filter(note => filter === 'all' || (filter === 'done' ? note.completed : !note.completed));
  const controlsLocked = busy !== null || editing !== null;

  async function initialize() {
    const generation = ++loadingGeneration.current;
    setLoading(true); setLoadError('');
    try {
      const [nextContext, data] = await Promise.all([request('api/context'), request('api/notes')]);
      if (!nextContext?.user || !Array.isArray(data?.items)) throw new Error('Не удалось прочитать список. Повторите загрузку.');
      if (generation === loadingGeneration.current) { setContext(nextContext); setNotes(data.items); }
    } catch (failure) { if (generation === loadingGeneration.current) setLoadError(failure.message); }
    finally { if (generation === loadingGeneration.current) setLoading(false); }
  }

  useEffect(() => {
    initialize();
    return () => { loadingGeneration.current++; };
  }, []);
  useEffect(() => { if (editing !== null) editInput.current?.focus(); }, [editing]);

  async function mutate(key, action, message) {
    if (operationInFlight.current) return false;
    operationInFlight.current = true;
    setBusy(key); setError(''); setNotice('');
    try { await action(); setNotice(message); return true; }
    catch (failure) { setError(failure.message); return false; }
    finally { operationInFlight.current = false; setBusy(null); }
  }

  async function add(event) {
    event.preventDefault();
    if (!body.trim() || !user || editing !== null) return;
    await mutate('add', async () => {
      const note = await request('api/notes', { method: 'POST', body: JSON.stringify({ body: body.trim() }) });
      setNotes(previous => [note, ...previous]); setBody(''); setFilter('all');
    }, 'Пункт добавлен.');
    requestAnimationFrame(() => addInput.current?.focus());
  }

  function closeEditor(id) {
    setEditing(null); setDraft('');
    requestAnimationFrame(() => editButtons.current.get(id)?.focus());
  }

  async function saveEdit(event, note) {
    event.preventDefault();
    if (!draft.trim() || note.author_id !== user?.id) return;
    const saved = await mutate(note.id, async () => {
      const updated = await request(`api/notes/${note.id}`, { method: 'PATCH', body: JSON.stringify({ body: draft.trim() }) });
      setNotes(previous => previous.map(item => item.id === updated.id ? updated : item));
    }, 'Изменения сохранены.');
    if (saved) closeEditor(note.id);
    else requestAnimationFrame(() => editInput.current?.focus());
  }

  async function toggle(note) {
    if (note.author_id !== user?.id || editing !== null) return;
    const saved = await mutate(note.id, async () => {
      const updated = await request(`api/notes/${note.id}`, { method: 'PATCH', body: JSON.stringify({ completed: !note.completed }) });
      setNotes(previous => previous.map(item => item.id === updated.id ? updated : item));
    }, note.completed ? 'Пункт возвращён в работу.' : 'Пункт выполнен.');
    requestAnimationFrame(() => {
      if (saved && filter !== 'all') filterButtons.current.get(filter)?.focus();
      else document.getElementById(`item-${note.id}`)?.focus();
    });
  }

  async function remove(note) {
    if (note.author_id !== user?.id || editing !== null) return;
    const removed = await mutate(note.id, async () => {
      await request(`api/notes/${note.id}`, { method: 'DELETE' });
      setNotes(previous => previous.filter(item => item.id !== note.id));
    }, 'Пункт удалён.');
    requestAnimationFrame(() => {
      if (removed) addInput.current?.focus();
      else document.getElementById(`delete-${note.id}`)?.focus();
    });
  }

  async function showProjects() {
    if (!integrationAvailable || projectsInFlight.current) return;
    projectsInFlight.current = true;
    setProjectLoading(true); setProjectError('');
    try { setProjects(await loadProjects(context.integration)); }
    catch (failure) { setProjectError(failure.message); }
    finally { projectsInFlight.current = false; setProjectLoading(false); requestAnimationFrame(() => projectsButton.current?.focus()); }
  }

  return <main className="app-shell">
    <header className="page-header">
      <div className="topline"><span className="brand"><span className="brand-mark"><Icon name="check" /></span>GIP VISION</span>
        {context && <span className={`connection ${offline ? 'offline' : ''}`}><span aria-hidden="true" />{offline ? 'Автономный режим' : user.display_name || user.name || 'Участник'}</span>}
      </div>
      <h1>Чек-лист команды</h1>
      <p>Общий список дел. Каждый управляет своими пунктами.</p>
    </header>

    <section className="checklist-card" aria-label="Общий чек-лист" aria-busy={loading}>
      {loading ? <div className="state-view" role="status"><span className="spinner" aria-hidden="true" /><p>Загружаем список…</p></div>
        : loadError ? <div className="state-view"><p className="error-text" role="alert">{loadError}</p><button className="button primary" onClick={initialize}>Повторить загрузку</button></div>
          : <>
            <div className="list-heading"><h2>Общий список</h2><span className="progress-label">Готово <strong>{completed}</strong> из {notes.length}</span></div>
            <div className="progress-track" role="progressbar" aria-label="Выполненные пункты" aria-valuemin={0} aria-valuemax={notes.length || 1} aria-valuenow={completed} aria-valuetext={`Готово ${completed} из ${notes.length}`}><span style={{ width: `${notes.length ? completed / notes.length * 100 : 0}%` }} /></div>

            <form className="add-form" onSubmit={add}>
              <label htmlFor="new-item">Что нужно сделать?</label>
              <div className="composer"><textarea ref={addInput} id="new-item" value={body} onChange={event => setBody(event.target.value)} maxLength={2000} rows={2} placeholder="Например, согласовать план на неделю" disabled={controlsLocked} />
                <button className="button primary" disabled={!body.trim() || controlsLocked}><Icon name="plus" />{busy === 'add' ? 'Добавляем…' : 'Добавить'}</button>
              </div>
            </form>

            <div className="list-toolbar"><div className="filters" role="group" aria-label="Показать пункты">{FILTERS.map(item => <button key={item.id} ref={node => { if (node) filterButtons.current.set(item.id, node); else filterButtons.current.delete(item.id); }} className={filter === item.id ? 'selected' : ''} aria-pressed={filter === item.id} onClick={() => setFilter(item.id)} disabled={controlsLocked}>{item.label}</button>)}</div></div>
            <div className="feedback" aria-live="polite" aria-atomic="true">{!error && notice && <span className="success-text"><Icon name="check" />{notice}</span>}</div>
            {error && <div className="action-error" role="alert">{error}</div>}

            {visible.length ? <ul className="checklist">{visible.map(note => {
              const own = note.author_id === user.id;
              const isEditing = editing === note.id;
              const label = note.body.length > 80 ? `${note.body.slice(0, 80)}…` : note.body;
              return <li className={`checklist-item ${note.completed ? 'is-complete' : ''}`} key={note.id} aria-busy={busy === note.id}>
                <input id={`item-${note.id}`} className="check-toggle" type="checkbox" checked={Boolean(note.completed)} disabled={!own || controlsLocked} onChange={() => toggle(note)} aria-label={`${note.completed ? 'Вернуть в работу' : 'Отметить выполненным'}: ${label}`} title={own ? undefined : 'Изменить пункт может его автор'} />
                <div className="item-content">
                  {isEditing ? <form className="edit-form" onSubmit={event => saveEdit(event, note)}><label className="sr-only" htmlFor={`edit-item-${note.id}`}>Текст пункта</label><textarea id={`edit-item-${note.id}`} ref={editInput} value={draft} maxLength={2000} rows={3} onChange={event => setDraft(event.target.value)} disabled={busy !== null} onKeyDown={event => { if (event.key === 'Escape' && busy === null) { event.preventDefault(); closeEditor(note.id); } }} /><div className="edit-actions"><button className="button primary small" disabled={busy !== null || !draft.trim() || draft.trim() === note.body}>{busy === note.id ? 'Сохраняем…' : 'Сохранить'}</button><button className="button quiet small" type="button" disabled={busy !== null} onClick={() => closeEditor(note.id)}>Отмена</button></div></form>
                    : <p className="item-body">{note.body}</p>}
                  <div className="item-meta"><span>{note.author_name || 'Участник'}</span><span className="meta-separator" aria-hidden="true">·</span><NoteDate value={note.created_at} /></div>
                </div>
                {own && !isEditing && <div className="item-actions"><button className="icon-button" ref={node => { if (node) editButtons.current.set(note.id, node); else editButtons.current.delete(note.id); }} aria-label={`Изменить пункт: ${label}`} title="Изменить" disabled={controlsLocked} onClick={() => { setEditing(note.id); setDraft(note.body); setError(''); setNotice(''); }}><Icon name="edit" /></button><button id={`delete-${note.id}`} className="icon-button delete-button" aria-label={`Удалить пункт: ${label}`} title="Удалить" disabled={controlsLocked} onClick={() => remove(note)}><Icon name="trash" /></button></div>}
              </li>;
            })}</ul> : <div className="empty-state"><span className="empty-icon"><Icon name={filter === 'done' ? 'check' : 'list'} /></span><h3>{!notes.length ? 'Пока нет пунктов' : filter === 'done' ? 'Готовые пункты появятся здесь' : 'Все пункты выполнены'}</h3><p>{!notes.length ? 'Добавьте первое дело в поле выше.' : filter === 'done' ? 'Отметьте выполненным один из своих пунктов.' : 'Можно выдохнуть или добавить новое дело.'}</p>{notes.length > 0 && <button className="button quiet small" onClick={() => setFilter('all')}>Показать все</button>}</div>}
          </>}
    </section>

    {context && <FilesPanel key={user.id} user={user} />}
    {context && <details className="projects-card"><summary><span><Icon name="folder" />Мои проекты</span><Icon className="details-arrow" name="arrow" /></summary><div className="projects-content">
      {!integrationAvailable ? <p>{offline ? 'Автономный режим: чек-лист работает полностью. Проекты доступны после входа в GIP VISION.' : 'Подключение к GIP VISION сейчас недоступно. Чек-лист продолжает работать.'}</p> : <>
        <div className="projects-toolbar"><p>Проекты, к которым у вас есть доступ в GIP VISION.</p><button ref={projectsButton} className="button secondary small" onClick={showProjects} disabled={projectLoading}>{projectLoading ? 'Загружаем…' : projectError ? 'Повторить' : projects ? 'Обновить' : 'Показать проекты'}</button></div>
        {projectError && <p className="project-error" role="alert">{projectError}</p>}
        <div aria-live="polite" aria-busy={projectLoading}>{projects && <>{projects.results.length ? <ul className="project-list">{projects.results.map(item => <li key={item.id}><Icon name="folder" /><span>{item.project_name || 'Без названия'}</span></li>)}</ul> : <p className="project-empty">Доступных проектов пока нет.</p>}{projects.count > projects.results.length && <p className="project-limit">Показано {projects.results.length} из {projects.count} проектов.</p>}</>}</div>
      </>}
    </div></details>}
    <footer className="page-footer">Создано в GIP VISION</footer>
  </main>;
}

createRoot(document.getElementById('root')).render(<App />);
