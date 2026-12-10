// src/features/schedule/SchedulePage.jsx
//
// Расписание вошедшего преподавателя: день или неделя.
//
// Что изменилось против эскиза:
// - данные из GET /lessons/mine - преподавателя сервер берёт из токена, а не из
//   фильтра на клиенте. Раньше список фильтровали по teacher_name, и это
//   работало только пока в БД один преподаватель;
// - неделя одним запросом (date_from/date_to) вместо «тянуть всё и резать на
//   клиенте»: при limit=500 на живой базе это уже не полная выборка;
// - поля реальные: discipline_name и room_number. Эскиз читал l.discipline и
//   l.auditorium - таких полей в API нет, и карточка выводила бы «undefined».

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { getMe, getMyLessons } from '../../services/api';

const timeHM = (v) => (v ? String(v).slice(0, 5) : '');

// ISO-дата в UTC-смысле: lesson_date хранится как date, и смещение в локальную
// зону сдвинуло бы «сегодня» на день у краёв света.
const isoDate = (d) => d.toISOString().slice(0, 10);

const addDays = (iso, n) => {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return isoDate(d);
};

const mondayOf = (iso) => {
  const d = new Date(`${iso}T00:00:00Z`);
  return addDays(iso, -((d.getUTCDay() + 6) % 7));
};

const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

export const SchedulePage = () => {
  const navigate = useNavigate();
  const [date, setDate] = useState(() => isoDate(new Date()));
  const [view, setView] = useState('day'); // 'day' | 'week'
  const [lessons, setLessons] = useState([]);
  const [teacher, setTeacher] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Кто вошёл - чтобы заголовок не врал «Пары преподавателя» без имени.
  useEffect(() => {
    getMe().then((d) => setTeacher(d?.teacher ?? null)).catch(() => {});
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = view === 'day'
        ? await getMyLessons({ date, limit: 200 })
        : await getMyLessons({ date_from: mondayOf(date), date_to: addDays(mondayOf(date), 6), limit: 200 });
      setLessons(data.items ?? []);
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }, [date, view]);

  useEffect(() => { load(); }, [load]);

  const byDay = useMemo(() => {
    const map = new Map();
    for (const l of lessons) {
      if (!map.has(l.lesson_date)) map.set(l.lesson_date, []);
      map.get(l.lesson_date).push(l);
    }
    for (const list of map.values()) {
      list.sort((a, b) => timeHM(a.start_time).localeCompare(timeHM(b.start_time)));
    }
    return map;
  }, [lessons]);

  const days = useMemo(() => {
    if (view === 'day') return [date];
    const mon = mondayOf(date);
    return Array.from({ length: 7 }, (_, i) => addDays(mon, i));
  }, [view, date]);

  const shift = (n) => setDate(addDays(date, view === 'day' ? n : n * 7));
  const weekdayLabel = (iso) => WEEKDAYS[(new Date(`${iso}T00:00:00Z`).getUTCDay() + 6) % 7];

  return (
    <div className="min-h-screen bg-slate-100 p-4 md:p-8 font-sans">
      <div className="max-w-7xl mx-auto space-y-6">
        <div className="bg-white p-6 rounded-xl shadow-sm border border-blue-100 flex flex-col md:flex-row justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold text-blue-900">Расписание</h1>
            <p className="text-sm text-gray-500 mt-1">
              Пары преподавателя{teacher ? ` · ${teacher.full_name}` : ''}
            </p>
          </div>
          <div className="flex gap-3 items-end flex-wrap">
            <div className="flex gap-1 items-center">
              <button onClick={() => shift(-1)}
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm hover:bg-gray-50" title="Назад">←</button>
              <button onClick={() => setDate(isoDate(new Date()))}
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm hover:bg-gray-50">Сегодня</button>
              <button onClick={() => shift(1)}
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm hover:bg-gray-50" title="Вперёд">→</button>
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-500 mb-1 uppercase">Дата</label>
              <input type="date" value={date} onChange={(e) => setDate(e.target.value)}
                className="border border-gray-300 rounded-lg px-4 py-2 text-sm" />
            </div>
            <div>
              <label className="block text-xs font-semibold text-gray-500 mb-1 uppercase">Вид</label>
              <select value={view} onChange={(e) => setView(e.target.value)}
                className="border border-gray-300 rounded-lg px-4 py-2 text-sm">
                <option value="day">День</option>
                <option value="week">Неделя</option>
              </select>
            </div>
          </div>
        </div>

        {loading && <div className="text-gray-500">Загрузка…</div>}
        {error && !loading && (
          <div className="bg-red-50 border border-red-200 text-red-700 text-sm px-4 py-3 rounded-lg">
            Ошибка {error.status}: {typeof error.detail === 'string' ? error.detail : 'не удалось загрузить расписание'}
            <button onClick={load} className="ml-3 underline">Повторить</button>
          </div>
        )}

        {!loading && !error && (
          <div className="space-y-6">
            {days.map((day) => {
              const items = byDay.get(day) ?? [];
              return (
                <div key={day} className="space-y-2">
                  <h2 className="text-sm font-bold text-blue-900 uppercase tracking-wide">
                    {weekdayLabel(day)}, {day.split('-').reverse().slice(0, 2).reverse().join('.')}
                    {items.length > 0 && <span className="text-gray-400 font-normal ml-2">· {items.length} пар</span>}
                  </h2>
                  {items.length === 0 ? (
                    <div className="text-sm text-gray-400 bg-white/60 rounded-lg px-4 py-3 border border-dashed border-gray-200">
                      Пар нет
                    </div>
                  ) : (
                    <div className="grid gap-3">
                      {items.map((l) => (
                        <button key={l.id} onClick={() => navigate(`/lessons/${l.id}`)}
                          className="text-left bg-white p-4 rounded-xl shadow-sm border border-blue-100 hover:border-blue-300 hover:shadow transition">
                          <div className="flex justify-between items-center gap-4">
                            <div className="min-w-0">
                              <div className="font-semibold text-blue-900 truncate">
                                {l.discipline_name || `Дисциплина #${l.discipline_id}`}
                              </div>
                              <div className="text-sm text-gray-500">
                                {l.group_number}
                                {l.room_number ? ` · ауд. ${l.room_number}` : ''}
                                {l.closed_at && <span className="text-emerald-700 ml-2">завершена</span>}
                              </div>
                            </div>
                            <div className="text-sm font-mono text-gray-700 whitespace-nowrap">
                              {timeHM(l.start_time)}–{timeHM(l.end_time)}
                            </div>
                          </div>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
