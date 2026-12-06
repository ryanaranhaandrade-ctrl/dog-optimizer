@echo off
title Build - Dog Optimizer
echo Instalando dependencias...
python -m pip install --upgrade pip
python -m pip install psutil pyinstaller

echo Gerando DogOptimizer.exe...
python -m PyInstaller --noconfirm --onefile --windowed ^
  --name "DogOptimizer" ^
  --uac-admin ^
  dog_optimizer.py

echo.
echo Pronto! O arquivo esta em: dist\DogOptimizer.exe
pause
