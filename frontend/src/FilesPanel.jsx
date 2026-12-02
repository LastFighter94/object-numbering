import React, { useRef, useState } from 'react';
import { request, uploadFile, downloadFile } from './api';

const sizeLabel = bytes => bytes < 1024 * 1024 ? `${Math.ceil(bytes / 1024)} КБ` : `${(bytes / 1024 / 1024).toFixed(1)} МиБ`;

export default function FilesPanel({ user }) {
  const [files, setFiles] = useState(null);
  const [limit, setLimit] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const input = useRef(null);
  const inFlight = useRef(false);

  async function run(action) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setError(''); setNotice('');
    try { await action(); }
    catch (failure) { setError(failure.message); }
    finally { inFlight.current = false; setBusy(false); }
  }

  async function refresh() {
    const result = await request('api/files');
    setFiles(result.items); setLimit(result.max_file_bytes);
  }

  function upload(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    run(async () => {
      if (limit && file.size > limit) throw new Error(`Файл должен быть не больше ${sizeLabel(limit)}.`);
      const uploaded = await uploadFile(file);
      setFiles(previous => [uploaded, ...(previous || [])]);
      setNotice('Файл сохранён.');
    }).finally(() => { if (input.current) input.current.value = ''; });
  }

  function download(file) {
    run(async () => {
      const { blob, name } = await downloadFile(file);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = name;
      document.body.append(link);
      try { link.click(); setNotice('Файл подготовлен к скачиванию.'); }
      finally { link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
    });
  }

  function remove(file) {
    run(async () => {
      await request(`api/files/${file.id}`, { method: 'DELETE' });
      setFiles(previous => previous.filter(item => item.id !== file.id));
      setNotice('Файл удалён.');
    });
  }

  return <details className="projects-card files-card" onToggle={event => {
    if (event.currentTarget.open && files === null) run(refresh);
  }}>
    <summary><span>Файлы команды</span><span className="details-arrow" aria-hidden="true">›</span></summary>
    <div className="projects-content" aria-busy={busy}>
      <div className="projects-toolbar"><p>Скачивать могут все участники, удалять — автор файла.{limit ? ` До ${sizeLabel(limit)} на файл.` : ''}</p>
        <div className="file-toolbar"><input ref={input} type="file" className="sr-only" aria-label="Выбрать файл" tabIndex={-1} disabled={busy || files === null} onChange={upload} />
          <button className="button secondary small" disabled={busy || files === null} onClick={() => input.current?.click()}>Загрузить файл</button>
          <button className="button quiet small" disabled={busy} onClick={() => run(refresh)}>Обновить</button></div>
      </div>
      {error && <p className="project-error" role="alert">{error}</p>}
      <div className="feedback" role="status">{busy ? 'Выполняем…' : notice}</div>
      {files?.length > 0 ? <ul className="file-list">{files.map(file => <li key={file.id}>
        <div className="file-description"><span>{file.name}</span><small>{sizeLabel(file.size)} · {file.author_name}</small></div>
        <div className="file-actions"><button className="button quiet small" disabled={busy} onClick={() => download(file)} aria-label={`Скачать ${file.name}`}>Скачать</button>
          {file.author_id === user.id && <button className="button quiet small" disabled={busy} onClick={() => remove(file)} aria-label={`Удалить ${file.name}`}>Удалить</button>}</div>
      </li>)}</ul> : files && <p>Пока нет файлов. Загрузите первый документ.</p>}
    </div>
  </details>;
}
