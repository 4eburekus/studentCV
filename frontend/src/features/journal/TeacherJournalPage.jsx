import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useNavigate, useParams } from 'react-router-dom';
import {
  closeLesson,
  getAttendanceReport,
  getStudents,
  patchAttendanceRecord,
  setAttendanceRecord,
} from '../../services/api';
import { parseScheduleTime, previewDelayMinutes, scheduleHM } from '../attendance/scheduleTime';

const STATUS_META = {
  PRESENT: { label: 'Был', cls: 'bg-green-50 text-green-700 border-green-200 hover:bg-green-100' },
  LATE: { label: 'Опоздал', cls: 'bg-yellow-50 text-yellow-700 border-yellow-200 hover:bg-yellow-100' },
  ABSENT: { label: 'Нет', cls: 'bg-red-50 text-red-700 border-red-200 hover:bg-red-100' },
};

const timeHM = (v) => (v ? String(v).slice(0, 5) : '');

// Диапазон отчёта в неделях от текущей. 4 назад + 4 вперёд = 9 недель × ~5 пар
// = ~45 колонок: таблица остаётся читаемой и заведомо ниже серверного потолка
// в 200 пар.
const RANGES = [
  { label: '2 недели', back: 1, fwd: 1 },
  { label: 'Месяц', back: 2, fwd: 2 },
  { label: 'Четверть', back: 6, fwd: 6 },
];

// ISO-дата (YYYY-MM-DD) из объекта Date. lesson_date хранится как date, и
// смещение в локальную зону сдвинуло бы «сегодня» на день у краёв света.
const isoDate = (d) => d.toISOString().slice(0, 10);

// Понедельник недели, содержащей iso. Все вычисления через UTC-методы:
// new Date('...T00:00:00Z') задаёт момент в UTC, а getDay/setDate работают в
// зоне машины: при смещении западнее UTC локальные часы ещё предыдущих суток,
// и getDay/setDate вернули бы прошлую неделю.
const isoMonday = (iso) => {
  const x = new Date(`${iso}T00:00:00Z`);
  const day = (x.getUTCDay() + 6) % 7;
  x.setUTCDate(x.getUTCDate() - day);
  return isoDate(x);
};

const addDays = (isoDate, n) => {
  const d = new Date(`${isoDate}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
};

/**
 * Правка одной ячейки.
 *
 * Время собирается через parseScheduleTime (UTC-смысл расписания) и показывается
 * через scheduleHM: обычный toLocaleTimeString перевёл бы вход 08:37 в 11:37 на
 * машине с +03:00, и сохранение без единого изменения сдвинуло бы отметку.
 */
const CellModal = ({ lesson, row, onClose, onSaved }) => {
  const cell = row.cells[String(lesson.id)];
  const [status, setStatus] = useState(cell?.status ?? 'PRESENT');
  const [time, setTime] = useState(cell?.entry_time ? scheduleHM(cell.entry_time) : `${timeHM(lesson.start_time)}:00`);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const needsTime = status !== 'ABSENT';
  const entryIso = needsTime ? parseScheduleTime(lesson.lesson_date, time) : null;
  const preview = needsTime
    ? previewDelayMinutes(lesson.lesson_date, timeHM(lesson.start_time), entryIso)
    : null;

  async function submit(e) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      if (cell?.record_id) {
        await patchAttendanceRecord(cell.record_id, { status, entry_time: entryIso });
      } else {
        // Записи нет (пара не закрыта, студент не отмечен) - создаём её.
        // PATCH по record_id для этого не годится: идентификатора просто нет.
        await setAttendanceRecord({
          lesson_id: lesson.id,
          student_id: row.student_id,
          status,
          entry_time: entryIso,
        });
      }
      await onSaved();
    } catch (err) {
      setError(typeof err.detail === 'string' ? err.detail : 'Сервер отклонил отметку');
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 bg-black/40 backdrop-blur-sm flex items-center justify-center z-50 p-4">
      <form onSubmit={submit} className="bg-white rounded-2xl shadow-xl w-full max-w-md overflow-hidden">
        <div className="bg-blue-900 px-6 py-4 flex justify-between items-center">
          <h2 className="text-lg font-bold text-white">Редактирование отметки</h2>
          <button type="button" onClick={onClose} className="text-blue-200 hover:text-white text-xl">&times;</button>
        </div>

        <div className="p-6 space-y-4">
          <div className="bg-slate-50 p-3 rounded-lg border border-gray-100 text-sm">
            <div className="text-gray-500">Студент:</div>
            <div className="font-bold text-gray-800">{row.full_name}</div>
            <div className="text-xs text-gray-500 mt-1">
              {lesson.lesson_date} · {timeHM(lesson.start_time)}–{timeHM(lesson.end_time)}
              {lesson.room_number ? ` · ауд. ${lesson.room_number}` : ''}
            </div>
          </div>

          <div>
            <label className="block text-sm font-semibold text-gray-700 mb-1">Статус</label>
            <select value={status} onChange={(e) => setStatus(e.target.value)}
              className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm focus:ring-2 focus:ring-blue-500 outline-none">
              <option value="PRESENT">Присутствовал (Был)</option>
              <option value="LATE">Опоздал</option>
              <option value="ABSENT">Отсутствовал</option>
            </select>
          </div>

          {needsTime && (
            <div>
              <label className="block text-sm font-semibold text-gray-700 mb-1">Время прихода</label>
              <input type="time" step="1" required value={time}
                onChange={(e) => setTime(e.target.value)}
                className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm focus:ring-2 focus:ring-blue-500 outline-none" />
              <p className="text-xs text-gray-500 mt-1">
                Опоздание: <strong>{preview ?? '—'} мин</strong> (считает сервер, здесь предпросмотр)
              </p>
              {needsTime && time.slice(0, 5) > timeHM(lesson.end_time) && (
                <p className="text-xs text-amber-700 mt-1">
                  Время позже конца пары ({timeHM(lesson.end_time)}) — будет засчитано опоздание {preview} мин.
                </p>
              )}
            </div>
          )}

          {cell?.is_manually_edited && (
            <p className="text-xs text-gray-500">
              Отметка уже правилась вручную — камера её больше не перетирает.
            </p>
          )}
          {cell?.frame_object_key && (
            <p className="text-xs text-amber-700">
              У текущей отметки есть кадр с камеры. После правки он будет снят.
            </p>
          )}

          {error && (
            <div className="bg-red-50 border border-red-200 text-red-700 text-sm px-3 py-2 rounded">
              {error}
            </div>
          )}

          <div className="pt-4 flex gap-3">
            <button type="button" onClick={onClose}
              className="flex-1 px-4 py-2 border border-gray-300 text-gray-700 rounded-lg hover:bg-gray-50 font-medium">
              Отмена
            </button>
            <button type="submit" disabled={saving || (needsTime && !time)}
              className="flex-1 px-4 py-2 bg-blue-700 text-white rounded-lg hover:bg-blue-800 font-medium disabled:opacity-50">
              {saving ? 'Сохранение…' : 'Сохранить'}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
};

export const TeacherJournalPage = () => {
  const { disciplineId } = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  // Группа берётся из query: карточка журнала — это пара (дисциплина, группа).
  const group = searchParams.get('group');

  // «Сейчас» фиксируется один раз при монтировании. Держать new Date() внутри
  // useMemo значит вызывать нечистую функцию во время рендера: значение может
  // измениться между рендерами одного экрана, и колонки таблицы поедут на
  // глазах у пользователя (линтер react/purity на этом и ловит).
  const [today] = useState(() => isoDate(new Date()));

  const [rangeIdx, setRangeIdx] = useState(1);
  const [data, setData] = useState(null);        // { lessons, rows }
  const [students, setStudents] = useState([]);  // текущий состав группы
  const [disciplineName, setDisciplineName] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [edit, setEdit] = useState(null);        // { lesson, row }
  const [closing, setClosing] = useState(null);

  const [from, to] = useMemo(() => {
    const { back, fwd } = RANGES[rangeIdx];
    const monday = isoMonday(today);
    return [addDays(monday, -7 * back), addDays(monday, 7 * (fwd - 1) + 6)];
  }, [rangeIdx, today]);

  const load = useCallback(async () => {
    if (!group) { setIsLoading(false); return; }
    setIsLoading(true);
    setError(null);
    try {
      const [report, groupStudents] = await Promise.all([
        getAttendanceReport({
          group_number: group,
          discipline_id: Number(disciplineId),
          date_from: from,
          date_to: to,
        }),
        getStudents({ group, is_active: true, limit: 500 }),
      ]);
      setData(report);
      setStudents(groupStudents.items);
      // Имя дисциплины берём из самого отчёта: lessons[].discipline_name уже
      // приходит сервером (JOIN), поэтому отдельный запрос за списком
      // дисциплин был бы лишним - на стенде их 271.
      setDisciplineName(report.lessons[0]?.discipline_name || `дисциплина #${disciplineId}`);
    } catch (e) {
      setError(e.detail || e.message || 'Не удалось загрузить журнал');
    } finally {
      setIsLoading(false);
    }
  }, [group, disciplineId, from, to]);

  useEffect(() => { load(); }, [load]);

  // Строки = журнал ПЛЮС текущий состав группы.
  //
  // Отчёт намеренно отдаёт только тех, у кого уже есть отметка (иначе список
  // группы раздувал бы таблицу пустыми строками). Но преподавателю нужно
  // отметить и того, кто ещё не отмечен, - поэтому состав добавляется здесь, а
  // не на сервере. Переведённый позже студент остаётся: его даёт отчёт.
  const rows = useMemo(() => {
    const byStudent = new Map((data?.rows ?? []).map((r) => [r.student_id, r]));
    const merged = [];

    for (const s of students) {
      const rec = byStudent.get(s.id);
      merged.push({
        student_id: s.id,
        full_name: s.full_name,
        group_number: s.group_number,
        cells: rec?.cells ?? {},
      });
      byStudent.delete(s.id);
    }
    // Остались те, кто в журнале есть, а в текущем составе уже нет.
    for (const r of byStudent.values()) merged.push(r);

    return merged.sort((a, b) => a.full_name.localeCompare(b.full_name, 'ru'));
  }, [data, students]);

  const lessons = data?.lessons ?? [];

  const handleFinish = async (lesson) => {
    if (!window.confirm(
      `Завершить пару ${lesson.lesson_date} ${timeHM(lesson.start_time)}?\n\n` +
      'Всем студентам группы без отметки будет поставлено «Отсутствовал». ' +
      'Отметки, пришедшие с камеры позже, исправят это автоматически.'
    )) return;
    setClosing(lesson.id);
    setNotice(null);
    try {
      const res = await closeLesson(lesson.id);
      setNotice(
        res.absent_created > 0
          ? `Проставлено отсутствий: ${res.absent_created}`
          : res.was_already_closed
            ? 'Пара уже была завершена'
            : 'Все студенты уже отмечены',
      );
      await load();
    } catch (e) {
      setError(e.detail || 'Не удалось завершить пару');
    } finally {
      setClosing(null);
    }
  };

  const formatDate = (d) => {
    const [, m, day] = d.split('-');
    return `${day}.${m}`;
  };

  return (
    <div className="min-h-screen bg-slate-100 p-4 md:p-8 font-sans">
      <div className="max-w-7xl mx-auto space-y-6">

        <div className="bg-white p-6 rounded-xl shadow-sm border border-blue-100 flex flex-col md:flex-row justify-between md:items-center gap-4">
          <div className="flex items-center gap-4">
            <button onClick={() => navigate('/journal')}
              className="text-gray-400 hover:text-blue-600 font-bold text-xl">←</button>
            <div>
              <h1 className="text-2xl font-bold text-blue-900">Журнал посещаемости</h1>
              <p className="text-sm text-gray-500 mt-1">
                {disciplineName} · Группа: {group || '—'} · {from} … {to}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {RANGES.map((r, i) => (
              <button key={r.label} onClick={() => setRangeIdx(i)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${i === rangeIdx
                  ? 'bg-blue-700 text-white border-blue-700'
                  : 'bg-white text-gray-600 border-gray-300 hover:bg-gray-50'}`}>
                {r.label}
              </button>
            ))}
          </div>
        </div>

        {!group && (
          <div className="bg-amber-50 border border-amber-200 text-amber-800 text-sm px-4 py-3 rounded-lg">
            Не указана группа. Журнал строится по паре «дисциплина + группа» —
            вернитесь к списку и выберите карточку.{' '}
            <button onClick={() => navigate('/journal')} className="underline font-semibold">К списку</button>
          </div>
        )}

        {error && (
          <div className="bg-red-50 border border-red-200 text-red-700 text-sm px-4 py-3 rounded-lg">
            {error}
            <button onClick={load} className="ml-3 underline">Повторить</button>
          </div>
        )}
        {notice && (
          <div className="bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm px-4 py-3 rounded-lg">
            {notice}
          </div>
        )}

        {isLoading && <div className="text-sm text-gray-500">Загрузка журнала…</div>}

        {!isLoading && group && lessons.length === 0 && (
          <div className="bg-white p-8 rounded-xl shadow-sm border border-blue-100 text-center text-gray-500">
            В выбранном периоде нет пар этой дисциплины для группы {group}.
          </div>
        )}

        {!isLoading && lessons.length > 0 && (
          <div className="bg-white rounded-xl shadow-sm border border-blue-100 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr>
                    <th className="px-4 py-4 bg-blue-800 text-white font-semibold sticky left-0 z-10 w-64 border-r border-blue-700">
                      ФИО Студента
                    </th>
                    {lessons.map((lesson) => (
                      <th key={lesson.id}
                        className="px-2 py-2 bg-blue-800 text-white font-semibold text-center border-r border-blue-700 min-w-[120px]">
                        <div className="flex flex-col items-center gap-1">
                          <span>{formatDate(lesson.lesson_date)}</span>
                          <span className="text-[10px] font-normal text-blue-200">
                            {timeHM(lesson.start_time)}–{timeHM(lesson.end_time)}
                          </span>
                          <button
                            onClick={() => handleFinish(lesson)}
                            disabled={Boolean(lesson.closed_at) || closing === lesson.id}
                            title={lesson.closed_at ? 'Пара уже завершена' : 'Проставить отсутствующим «Нет»'}
                            className={`text-[10px] px-2 py-1 rounded transition-colors ${lesson.closed_at
                              ? 'bg-blue-700 text-blue-200 cursor-not-allowed'
                              : 'bg-red-600 hover:bg-red-700 text-white'}`}>
                            {closing === lesson.id ? '…' : lesson.closed_at ? '✓' : 'Стоп'}
                          </button>
                        </div>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, idx) => (
                    <tr key={row.student_id}
                      className={`border-b border-gray-100 ${idx % 2 === 0 ? 'bg-white' : 'bg-slate-50'}`}>
                      <td className="px-4 py-3 font-medium text-gray-800 sticky left-0 bg-inherit border-r border-gray-200 shadow-[2px_0_5px_rgba(0,0,0,0.05)]">
                        {row.full_name}
                        {row.group_number !== group && (
                          <span className="text-[10px] text-amber-600 ml-1" title="Студент переведён в другую группу, отметки старой группы сохранены">
                            ({row.group_number})
                          </span>
                        )}
                      </td>
                      {lessons.map((lesson) => {
                        const cell = row.cells[String(lesson.id)];
                        const meta = cell ? STATUS_META[cell.status] : null;
                        return (
                          <td key={`${row.student_id}_${lesson.id}`} className="p-2 border-r border-gray-100 text-center">
                            <button onClick={() => setEdit({ lesson, row })}
                              className={`w-full py-2 rounded-lg font-bold text-sm transition-colors flex flex-col items-center justify-center
                                ${!cell ? 'text-gray-400 hover:bg-gray-100 border border-dashed border-gray-200' : ''}
                                ${meta ? meta.cls : ''}`}
                              title={cell?.is_manually_edited ? 'Изменено вручную' : 'С камеры'}>
                              {cell ? (
                                <>
                                  <span>{meta?.label ?? cell.status}</span>
                                  <span className="text-[10px] opacity-70 font-normal mt-0.5">
                                    {cell.entry_time ? scheduleHM(cell.entry_time)
                                      : cell.status === 'LATE' ? `+${cell.delay_minutes}м` : '—'}
                                  </span>
                                </>
                              ) : '—'}
                            </button>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="px-4 py-3 text-xs text-gray-500 border-t border-gray-100">
              Строк: {rows.length} · колонок (пар): {lessons.length}. Клик по ячейке — ручная отметка;
              «Стоп» завершает пару и проставляет «Нет» всем неотмеченным.
            </div>
          </div>
        )}
      </div>

      {edit && (
        <CellModal lesson={edit.lesson} row={edit.row}
          onClose={() => setEdit(null)}
          onSaved={async () => { setEdit(null); await load(); }} />
      )}
    </div>
  );
};
