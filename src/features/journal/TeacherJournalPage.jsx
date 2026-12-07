import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';

const mockStudents = [
  { id: 1, full_name: 'Охламон Григорий Алексеевич' },
  { id: 2, full_name: 'Великий Павел' },
  { id: 3, full_name: 'Смирнов Даниил Дмитриевич' },
  { id: 4, full_name: 'Легендарный Никита' },
];

const mockDates = ['2026-11-10', '2026-11-17', '2026-11-24', '2026-12-01', '2026-12-08'];

const initialGrades = {
  '1_2026-11-10': 'H',
  '2_2026-11-10': 'L',
  '1_2026-11-17': 'H',
};

export const TeacherJournalPage = () => {
  const navigate = useNavigate();
  const [grades, setGrades] = useState(initialGrades);

  const handleLogout = () => {
    localStorage.removeItem('token');
    navigate('/login');
  };

  const toggleGrade = (studentId, date) => {
    const key = `${studentId}_${date}`;
    const current = grades[key];
    
    let nextState = '';
    if (!current) nextState = 'H';
    else if (current === 'H') nextState = 'L';
    else nextState = '';

    setGrades(prev => {
      const newGrades = { ...prev };
      if (nextState === '') {
        delete newGrades[key];
      } else {
        newGrades[key] = nextState;
      }
      return newGrades;
    });
  };

  return (
    <div className="min-h-screen bg-slate-100 p-4 md:p-8 font-sans">
      <div className="max-w-7xl mx-auto space-y-6">
        
        <div className="bg-white p-6 rounded-xl shadow-sm border border-blue-100 flex justify-between items-center">
          <div>
            <h1 className="text-2xl font-bold text-blue-900">Журнал посещаемости</h1>
            <p className="text-sm text-gray-500 mt-1">Дисциплина: Веб-разработка · Группа: 23-ИСбо-04</p>
          </div>
          <button onClick={handleLogout} className="text-sm text-red-600 hover:text-red-800 font-semibold border border-red-200 px-4 py-2 rounded-lg hover:bg-red-50 transition-colors">
            Выйти
          </button>
        </div>

        <div className="bg-white rounded-xl shadow-sm border border-blue-100 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr>
                  <th className="px-4 py-4 bg-blue-800 text-white font-semibold sticky left-0 z-10 w-64 border-r border-blue-700">
                    ФИО Студента
                  </th>
                  {mockDates.map(date => (
                    <th key={date} className="px-4 py-4 bg-blue-800 text-white font-semibold text-center border-r border-blue-700 min-w-[100px]">
                      {new Date(date).toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' })}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {mockStudents.map((student, idx) => (
                  <tr key={student.id} className={`border-b border-gray-100 ${idx % 2 === 0 ? 'bg-white' : 'bg-slate-50'}`}>
                    <td className="px-4 py-3 font-medium text-gray-800 sticky left-0 bg-inherit border-r border-gray-200 shadow-[2px_0_5px_rgba(0,0,0,0.05)]">
                      {student.full_name}
                    </td>
                    {mockDates.map(date => {
                      const grade = grades[`${student.id}_${date}`];
                      return (
                        <td key={`${student.id}_${date}`} className="p-2 border-r border-gray-100 text-center">
                          <button
                            onClick={() => toggleGrade(student.id, date)}
                            className={`w-10 h-10 rounded-lg font-bold text-lg transition-colors flex items-center justify-center mx-auto
                              ${!grade ? 'hover:bg-gray-200 text-transparent hover:text-gray-400' : ''}
                              ${grade === 'H' ? 'bg-green-100 text-green-700 hover:bg-green-200' : ''}
                              ${grade === 'L' ? 'bg-yellow-100 text-yellow-700 hover:bg-yellow-200' : ''}
                            `}
                          >
                            {grade === 'H' ? 'Б' : grade === 'L' ? 'О' : '—'}
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          
          <div className="bg-gray-50 p-4 border-t border-gray-100 flex gap-6 text-sm text-gray-600">
            <div className="flex items-center gap-2"><span className="w-6 h-6 rounded bg-green-100 text-green-700 flex items-center justify-center font-bold text-xs">Б</span> Был</div>
            <div className="flex items-center gap-2"><span className="w-6 h-6 rounded bg-yellow-100 text-yellow-700 flex items-center justify-center font-bold text-xs">О</span> Опоздал</div>
            <div className="flex items-center gap-2"><span className="w-6 h-6 rounded bg-gray-200 text-gray-400 flex items-center justify-center font-bold text-xs">—</span> Отсутствовал</div>
          </div>
        </div>

      </div>
    </div>
  );
};