import React, { useState } from 'react';
import { useNotifications } from '../../context/NotificationContext';

export const RecognitionWindow = () => {
  const { addNotification } = useNotifications();
  const [isScanning, setIsScanning] = useState(true);
  const [detectedStudent, setDetectedStudent] = useState(null);

  const simulateDetection = () => {
    setDetectedStudent({
      id: 1,
      full_name: 'Вишняков Григорий Алексеевич',
      group_number: '23-ИСбо-4',
      confidence: 0.92,
    });
    setIsScanning(false);
  };

  const handleConfirm = () => {
    addNotification('success', 'Студент отмечен', `${detectedStudent.full_name} успешно добавлен в журнал.`);
    setDetectedStudent(null);
    setIsScanning(true);
  };

  const handleCancel = () => {
    setDetectedStudent(null);
    setIsScanning(true);
  };

  return (
    <div className="min-h-screen bg-slate-100 p-4 md:p-8 font-sans">
      <div className="max-w-5xl mx-auto space-y-6">
        
        {/* Шапка страницы в стиле остальных страниц */}
        <div className="bg-white p-6 rounded-xl shadow-sm border border-blue-100 flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
          <div>
            <h1 className="text-2xl font-bold text-blue-900">Модуль распознавания</h1>
            <p className="text-sm text-gray-500 mt-1">Аудитория Б-407 · Пара "Управление проектами в сфере информационных технологий"</p>
          </div>
          <div className="flex gap-3">
             <span className="px-3 py-1 bg-green-100 text-green-700 text-sm font-bold rounded-full flex items-center gap-2">
                <span className="w-2 h-2 rounded-full bg-green-500 animate-pulse"></span>
                Камера активна
             </span>
          </div>
        </div>

        {/* Окно камеры (внутри белой карточки) */}
        <div className="bg-white p-2 md:p-4 rounded-xl shadow-sm border border-blue-100">
          <div className="relative w-full aspect-video bg-gray-900 rounded-lg overflow-hidden border border-gray-200">
            
            {/* Заглушка под видеопоток */}
            <div className="absolute inset-0 flex items-center justify-center bg-[radial-gradient(ellipse_at_center,_var(--tw-gradient-stops))] from-gray-800 to-gray-950">
              <span className="text-gray-500 font-mono text-sm animate-pulse tracking-widest">
                [ ОЖИДАНИЕ ВИДЕОПОТОКА... ]
              </span>
            </div>

            {/* Прицел */}
            {isScanning && (
              <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
                <div className="w-64 h-80 border-2 border-dashed border-blue-400/50 rounded-3xl relative animate-pulse">
                  <div className="absolute -top-1 -left-1 w-6 h-6 border-t-4 border-l-4 border-blue-400 rounded-tl-lg"></div>
                  <div className="absolute -top-1 -right-1 w-6 h-6 border-t-4 border-r-4 border-blue-400 rounded-tr-lg"></div>
                  <div className="absolute -bottom-1 -left-1 w-6 h-6 border-b-4 border-l-4 border-blue-400 rounded-bl-lg"></div>
                  <div className="absolute -bottom-1 -right-1 w-6 h-6 border-b-4 border-r-4 border-blue-400 rounded-br-lg"></div>
                  <div className="absolute -bottom-8 left-1/2 -translate-x-1/2 text-blue-400 text-xs font-mono tracking-widest bg-black/60 px-3 py-1 rounded-full border border-blue-400/30">
                    ПОИСК ЛИЦА
                  </div>
                </div>
              </div>
            )}

            {/* Оверлей с результатом распознавания */}
            {detectedStudent && (
              <div className="absolute inset-0 bg-gray-900/60 backdrop-blur-sm flex items-center justify-center z-10 transition-all">
                <div className="bg-white p-6 rounded-xl shadow-2xl w-full max-w-sm animate-fade-in border-t-4 border-blue-700">
                  
                  <div className="flex justify-between items-start mb-4">
                    <div>
                      <h2 className="text-lg font-bold text-blue-900">{detectedStudent.full_name}</h2>
                      <p className="text-sm text-gray-500">Группа: {detectedStudent.group_number}</p>
                    </div>
                    <div className="bg-blue-50 text-blue-700 font-bold px-3 py-1 rounded-full text-sm border border-blue-100">
                      {Math.round(detectedStudent.confidence * 100)}%
                    </div>
                  </div>

                  <div className="bg-slate-50 p-3 rounded-lg text-sm text-gray-600 mb-6 border border-gray-100">
                    Студент распознан. Подтвердите его присутствие на паре или отмените действие, если система ошиблась.
                  </div>

                  <div className="flex gap-3">
                    <button onClick={handleCancel} className="flex-1 py-2.5 border border-gray-300 text-gray-700 rounded-lg font-semibold hover:bg-gray-50 transition-colors">
                      Отмена
                    </button>
                    <button onClick={handleConfirm} className="flex-1 py-2.5 bg-blue-700 hover:bg-blue-800 text-white rounded-lg font-semibold shadow-sm transition-colors">
                      Подтвердить
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Панель управления (для теста) */}
        <div className="bg-white p-4 rounded-xl shadow-sm border border-blue-100 flex items-center justify-between">
          <span className="text-sm text-gray-500 font-medium">Эмулятор CV-модуля (для прототипа):</span>
          <button 
            onClick={simulateDetection} 
            disabled={!isScanning} 
            className="bg-blue-50 text-blue-700 border border-blue-200 hover:bg-blue-100 disabled:opacity-50 px-4 py-2 rounded-lg text-sm font-semibold transition-colors"
          >
            Сымитировать распознавание
          </button>
        </div>

      </div>
    </div>
  );
};