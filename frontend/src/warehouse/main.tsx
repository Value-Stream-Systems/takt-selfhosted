import React from 'react';
import { createRoot } from 'react-dom/client';
import WarehouseApp from './WarehouseApp';
import './warehouse.css';

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <WarehouseApp />
  </React.StrictMode>,
);
