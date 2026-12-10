import React, { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useNotifications } from '../../context/NotificationContext';

const mockStudents = [
  { id: 1, full_name: 'Охламон Григорий Алексеевич' },
  { id: 2, full_name: 'Великий Павел' },
  { id: 3, full_name: 'Смирнов Даниил Дмитриевич' },
  { id: 4, full_name: 'Легендарный Никита' },
];

const mockDates = ['2026-11-10', '2026-11-17', '2026-11-24', '2026-12-01', '2026-12-08'];

const initialGrades = {
  '1_2026-11-10': { status: 'PRESENT', time: '08:25', source: 'auto' },
  '2_2026-11-10': { status: 'LATE', time: '08:45', source: 'auto' },
  '1_2026-11-17': { status: 'PRESENT', time: '08:28', source: 'manual' },
};

export const TeacherJournalPage = () => {
  const { disciplineId } = useParams();
  const navigate = useNavigate();
  const { addNotification } = useNotifications();
  
  const [grades, setGrades] = useState(initialGrades);
  const [isModalOpen, setIsModalOpen] = useState(false);
  
  // Состояние для редактируемой ячейки
  const [editCell, setEditCell] = useState(null); // { studentId, date }
  const [editForm, setEditForm] = useState({ status: 'PRESENT', time: '08:30', source: 'manual' });

  const openModal = (studentId, date) => {
    const key = `${studentId}_${date}`;
    const current = grades[key] || { status: 'ABSENT', time: '', source: 'none' };
    setEditCell({ studentId, date });
    setEditForm({ status: current.status, time: current.time, source: current.source });
    setIsModalOpen(true);
  };

  const handleSave = () => {
    const key = `${editCell.studentId}_${editCell.date}`;
    setGrades(prev => ({
      ...prev,
      [key]: { status: editForm.status, time: editForm.time, source: 'manual' }
    }));
    setIsModalOpen(false);
    addNotification('success', 'Данные обновлены', 'Запись успешно изменена вручную.');
  };

  const handleFinishDate = (date) => {
    if(window.confirm(`Завершить отметки за ${date}? Всем неотмеченным студентам будет поставлен статус "Отсутствовал".`)) {
      addNotification('success', 'Отметки завершены', `Автоматический сбор данных за ${date} остановлен.`);
    }
  };

  const formatDate = (dateStr) => new Date(dateStr).toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });

  return (
    <div className="min-h-screen bg-slate-100 p-4 md:p-8 font-sans">
      <div className="max-w-7xl mx-auto space-y-6">
        
        <div className="bg-white p-6 rounded-xl shadow-sm border border-blue-100 flex justify-between items-center">
          <div className="flex items-center gap-4">
             <button onClick={() => navigate('/journal')} className="text-gray-400 hover:text-blue-600 font-bold text-xl">←</button>
             <div>
               <h1 className="text-2xl font-bold text-blue-900">Журнал посещаемости</h1>
               <p className="text-sm text-gray-500 mt-1">Дисциплина ID: {disciplineId} · Группа: 23-ИСбо-04</p>
             </div>
          </div>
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
                    <th key={date} className="px-2 py-2 bg-blue-800 text-white font-semibold text-center border-r border-blue-700 min-w-[120px]">
                      <div className="flex flex-col items-center gap-1">
                        <span>{formatDate(date)}</span>
                        <button 
                          onClick={() => handleFinishDate(date)}
                          className="text-[10px] bg-red-600 hover:bg-red-700 text-white px-2 py-1 rounded transition-colors"
                        >
                          Стоп
                        </button>
                      </div>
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
                            onClick={() => openModal(student.id, date)}
                            className={`w-full py-2 rounded-lg font-bold text-sm transition-colors flex flex-col items-center justify-center
                              ${!grade ? 'text-gray-400 hover:bg-gray-100 border border-dashed border-gray-200' : ''}
                              ${grade?.status === 'PRESENT' ? 'bg-green-50 text-green-700 border border-green-200 hover:bg-green-100' : ''}
                              ${grade?.status === 'LATE' ? 'bg-yellow-50 text-yellow-700 border border-yellow-200 hover:bg-yellow-100' : ''}
                              ${grade?.status === 'ABSENT' ? 'bg-red-50 text-red-700 border border-red-200 hover:bg-red-100' : ''}
                            `}
                          >
                            {grade ? (
                              <>
                                <span>{grade.status === 'PRESENT' ? 'Был' : grade.status === 'LATE' ? 'Опоздал' : 'Нет'}</span>
                                <span className="text-[10px] opacity-70 font-normal mt-0.5">{grade.time || '—'}</span>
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
        </div>

      </div>

      {/* МОДАЛЬНОЕ ОКНО РЕДАКТИРОВАНИЯ */}
      {isModalOpen && editCell && (
        <div className="fixed inset-0 bg-black/40 backdrop-blur-sm flex items-center justify-center z-50 p-4">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-md overflow-hidden animate-fade-in">
            <div className="bg-blue-900 px-6 py-4 flex justify-between items-center">
              <h2 className="text-lg font-bold text-white">Редактирование отметки</h2>
              <button onClick={() => setIsModalOpen(false)} className="text-blue-200 hover:text-white text-xl">&times;</button>
            </div>
            
            <div className="p-6 space-y-4">
              <div className="bg-slate-50 p-3 rounded-lg border border-gray-100 text-sm mb-2">
                <div className="text-gray-500">Студент:</div>
                <div className="font-bold text-gray-800">{mockStudents.find(s => s.id === editCell.studentId)?.full_name}</div>
              </div>

              <div>
                <label className="block text-sm font-semibold text-gray-700 mb-1">Статус</label>
                <select 
                  value={editForm.status} 
                  onChange={e => setEditForm({...editForm, status: e.target.value})}
                  className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm focus:ring-2 focus:ring-blue-500 outline-none"
                >
                  <option value="PRESENT">Присутствовал (Был)</option>
                  <option value="LATE">Опоздал</option>
                  <option value="ABSENT">Отсутствовал</option>
                </select>
              </div>

              <div>
                <label className="block text-sm font-semibold text-gray-700 mb-1">Время прихода</label>
                <input 
                  type="time" 
                  value={editForm.time} 
                  onChange={e => setEditForm({...editForm, time: e.target.value})}
                  className="w-full border border-gray-300 rounded-lg px-4 py-2 text-sm focus:ring-2 focus:ring-blue-500 outline-none"
                />
              </div>

              <div className="flex items-center justify-between pt-2">
                <div className="text-sm text-gray-500">
                  Источник: <span className="font-semibold">{editForm.source === 'auto' ? 'CV-камера' : editForm.source === 'manual' ? 'Вручную' : 'Нет'}</span>
                </div>
              </div>

              <div className="pt-4 flex gap-3">
                <button onClick={() => setIsModalOpen(false)} className="flex-1 px-4 py-2 border border-gray-300 text-gray-700 rounded-lg hover:bg-gray-50 font-medium transition-colors">
                  Отмена
                </button>
                <button onClick={handleSave} className="flex-1 px-4 py-2 bg-blue-700 text-white rounded-lg hover:bg-blue-800 font-medium transition-colors shadow-sm">
                  Сохранить
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

    </div>
  );
};