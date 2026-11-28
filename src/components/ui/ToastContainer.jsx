import React from 'react';
import { useNotifications } from '../../context/NotificationContext';

export const ToastContainer = () => {
  const { toasts, removeToast } = useNotifications();

  const bgColors = {
    success: 'bg-green-600',
    error: 'bg-red-600',
    warning: 'bg-yellow-500',
    info: 'bg-blue-600'
  };

  return (
    <div className="fixed bottom-4 right-4 z-100 flex flex-col gap-2">
      {toasts.map(toast => (
        <div 
          key={toast.toastId} 
          className={`${bgColors[toast.type] || bgColors.info} text-white px-4 py-3 rounded-lg shadow-lg flex items-center justify-between min-w-75 animate-slide-in`}
        >
          <div>
            <div className="font-bold text-sm">{toast.title}</div>
            <div className="text-xs opacity-90">{toast.message}</div>
          </div>
          <button onClick={() => removeToast(toast.toastId)} className="ml-4 text-white hover:text-gray-200">
            ✕
          </button>
        </div>
      ))}
    </div>
  );
};