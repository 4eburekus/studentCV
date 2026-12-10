import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { getMyDisciplines, logout } from '../../services/api';

export const DisciplinesListPage = () => {
  const navigate = useNavigate();
  const [items, setItems] = useState([]);
  const [teacher, setTeacher] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await getMyDisciplines();
      setItems(data.items);
      setTeacher(data.teacher_full_name);
    } catch (e) {
      // 401 обработан в api.js (редирект на /login); здесь показываем текст
      // для всех остальных случаев.
      setError(e.detail || e.message || 'Не удалось загрузить дисциплины');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const handleLogout = () => {
    logout();
    navigate('/login');
  };

  return (
    <div className="min-h-screen bg-slate-100 p-4 md:p-8 font-sans">
      <div className="max-w-5xl mx-auto space-y-6">

        <div className="bg-white p-6 rounded-xl shadow-sm border border-blue-100 flex justify-between items-center">
          <div>
            <h1 className="text-2xl font-bold text-blue-900">Мои дисциплины</h1>
            <p className="text-sm text-gray-500 mt-1">
              Выберите дисциплину для ведения журнала{teacher ? ` · ${teacher}` : ''}
            </p>
          </div>
          <button onClick={handleLogout} className="text-sm text-red-600 hover:text-red-800 font-semibold border border-red-200 px-4 py-2 rounded-lg hover:bg-red-50 transition-colors">
            Выйти
          </button>
        </div>

        {error && (
          <div className="bg-red-50 border border-red-200 text-red-700 text-sm px-4 py-3 rounded-lg">
            {error}
            <button onClick={load} className="ml-3 underline">Повторить</button>
          </div>
        )}

        {isLoading && <div className="text-sm text-gray-500">Загрузка…</div>}

        {!isLoading && items.length === 0 && (
          <div className="bg-white p-8 rounded-xl shadow-sm border border-blue-100 text-center text-gray-500">
            У вас пока нет дисциплин. Журнал появляется после того, как
            администратор заведёт дисциплину на вашего преподавателя и
            поставит пары.
          </div>
        )}

        {/* Карточка = пара (дисциплина, группа), а не одна дисциплина: у одной
            дисциплины могут быть занятия многих групп, и журнал «по
            дисциплине» без группы не определён. */}
        <div className="grid gap-4 md:grid-cols-2">
          {items.map(disc => (
            <div
              key={`${disc.discipline_id}_${disc.group_number ?? 'none'}`}
              onClick={() => disc.group_number &&
                navigate(`/journal/${disc.discipline_id}?group=${encodeURIComponent(disc.group_number)}`)}
              className={`bg-white p-5 rounded-xl shadow-sm border border-blue-100 hover:border-blue-300 hover:shadow transition flex flex-col justify-between ${disc.group_number ? 'cursor-pointer' : 'opacity-80'}`}
            >
              <div>
                <h2 className="text-lg font-bold text-blue-900">{disc.name}</h2>
                <p className="text-sm text-gray-500 mt-1">
                  Группа: {disc.group_number ?? '—'}
                </p>
              </div>
              <div className="mt-4 flex justify-between items-center">
                <span className="text-xs font-semibold bg-blue-50 text-blue-700 px-2 py-1 rounded border border-blue-100">
                  {disc.lessons} пар
                </span>
                {disc.group_number ? (
                  <span className="text-blue-600 text-sm font-semibold">Открыть журнал →</span>
                ) : (
                  <span className="text-amber-700 text-xs font-semibold">Расписание не заведено</span>
                )}
              </div>
            </div>
          ))}
        </div>

      </div>
    </div>
  );
};
