import React from 'react';
import { useNavigate } from 'react-router-dom';

const mockDisciplines = [
  { id: 1, name: 'Веб-разработка', group: '23-ИСбо-04', type: 'Лекция' },
  { id: 2, name: 'Управление проектами', group: '23-ИСбо-04', type: 'Практика' },
  { id: 3, name: 'Базы данных', group: '21-ПИ-01', type: 'Лаборатория' },
];

export const DisciplinesListPage = () => {
  const navigate = useNavigate();

  const handleLogout = () => {
    localStorage.removeItem('token');
    navigate('/login');
  };

  return (
    <div className="min-h-screen bg-slate-100 p-4 md:p-8 font-sans">
      <div className="max-w-5xl mx-auto space-y-6">
        
        <div className="bg-white p-6 rounded-xl shadow-sm border border-blue-100 flex justify-between items-center">
          <div>
            <h1 className="text-2xl font-bold text-blue-900">Мои дисциплины</h1>
            <p className="text-sm text-gray-500 mt-1">Выберите дисциплину для ведения журнала</p>
          </div>
          <button onClick={handleLogout} className="text-sm text-red-600 hover:text-red-800 font-semibold border border-red-200 px-4 py-2 rounded-lg hover:bg-red-50 transition-colors">
            Выйти
          </button>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          {mockDisciplines.map(disc => (
            <div 
              key={disc.id} 
              onClick={() => navigate(`/journal/${disc.id}`)}
              className="bg-white p-5 rounded-xl shadow-sm border border-blue-100 hover:border-blue-300 hover:shadow transition cursor-pointer flex flex-col justify-between"
            >
              <div>
                <h2 className="text-lg font-bold text-blue-900">{disc.name}</h2>
                <p className="text-sm text-gray-500 mt-1">Группа: {disc.group}</p>
              </div>
              <div className="mt-4 flex justify-between items-center">
                <span className="text-xs font-semibold bg-blue-50 text-blue-700 px-2 py-1 rounded border border-blue-100">{disc.type}</span>
                <span className="text-blue-600 text-sm font-semibold">Открыть журнал →</span>
              </div>
            </div>
          ))}
        </div>

      </div>
    </div>
  );
};