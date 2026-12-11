@echo off
setlocal
chcp 65001 >nul
title VV - LoRA finetune

rem ==========================================================================
rem  VV portable - LoRA finetuning helper
rem
rem  RUN THIS ON ANOTHER COMPUTER THAT HAS AN NVIDIA GPU.
rem  Training needs PyTorch + CUDA and a few GB of free disk space, so do not
rem  run it on a machine where the USB stick is your only storage.
rem
rem  What this script does:
rem    1. checks the system Python
rem    2. creates a .venv in this folder
rem    3. installs PyTorch and the training dependencies
rem    4. exports training data from memory\
rem    5. runs the LoRA finetuning
rem
rem  Optional: extra arguments are forwarded to train_lora.py, for example:
rem    finetune.bat --4bit
rem    finetune.bat --epochs 2 --lora-r 8
rem
rem  For --4bit training on an 8 GB GPU, install bitsandbytes first:
rem    pip install bitsandbytes
rem
rem  NOTE: if your CUDA version is not 12.1, edit TORCH_INDEX below.
rem ==========================================================================

set "TORCH_INDEX=https://download.pytorch.org/whl/cu121"

rem move to the VV-USB root, this .bat lives in train\
cd /d "%~dp0.."

echo.
echo ============================================================
echo  VV LoRA finetuning
echo  Working folder: %CD%
echo  NOTE: run this on a computer with an NVIDIA GPU.
echo ============================================================
echo.

rem ---- 1. check Python ------------------------------------------------------
echo [1/6] Checking Python...
where python >nul 2>nul
if errorlevel 1 goto :no_python
python --version
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 goto :bad_python
echo       Python is OK.

rem ---- 2. create virtual environment ---------------------------------------
if exist ".venv\Scripts\python.exe" goto :venv_ready
echo [2/6] Creating virtual environment .venv ...
python -m venv .venv
if errorlevel 1 goto :venv_failed
:venv_ready
if exist ".venv\Scripts\python.exe" goto :venv_ok
goto :venv_failed
:venv_ok
call ".venv\Scripts\activate.bat"
echo       Virtual environment is ready.

rem ---- 3. install PyTorch --------------------------------------------------
echo [3/6] Installing PyTorch, this may download a few GB ...
echo       Wheel index: %TORCH_INDEX%
python -m pip install torch --index-url %TORCH_INDEX%
if errorlevel 1 goto :torch_cpu
goto :torch_check
:torch_cpu
echo.
echo       [WARN] CUDA PyTorch install failed, trying the default wheel.
echo              Training still works on CPU, but it will be VERY slow.
python -m pip install torch
if errorlevel 1 goto :pip_failed
:torch_check
python -c "import torch; print('      torch', torch.__version__, '| CUDA available:', torch.cuda.is_available())"
if errorlevel 1 goto :pip_failed

rem ---- 4. install the rest of the dependencies ------------------------------
echo [4/6] Installing training dependencies from train\requirements.txt ...
python -m pip install -r train\requirements.txt
if errorlevel 1 goto :pip_failed
echo       Dependencies are ready.

rem ---- 5. export training data ---------------------------------------------
echo [5/6] Exporting training data from memory\ ...
python train\export_dataset.py
if errorlevel 1 goto :export_failed
if exist "train\data\vv_sft.jsonl" goto :data_ok
echo.
echo [ERROR] No training data was exported.
echo         Chat with VV a few times first, then run this file again.
echo         Data is written to memory\episodes.jsonl automatically.
pause
exit /b 1
:data_ok

rem ---- 6. run the finetuning -----------------------------------------------
echo.
echo [6/6] Starting LoRA training ...
python train\train_lora.py %*
if errorlevel 1 goto :train_failed

echo.
echo ============================================================
echo  Done. The LoRA adapter is saved in train\out\vv-lora
echo  Next step: read train\convert_lora_to_gguf.md and convert it
echo  to GGUF, then put it into models\ and reference it in config.json.
echo ============================================================
echo.
pause
exit /b 0

rem ---- error handlers ------------------------------------------------------
:no_python
echo.
echo [ERROR] Python was not found on PATH.
echo         Install Python 3.10+ 64-bit from python.org and check
echo         "Add python.exe to PATH" during setup, then run this file again.
pause
exit /b 1

:bad_python
echo.
echo [ERROR] Python 3.9 or newer is required.
echo         If typing python opens the Microsoft Store, disable the
echo         python.exe app execution alias in Windows Settings, or install
echo         Python from python.org and check "Add python.exe to PATH".
pause
exit /b 1

:venv_failed
echo.
echo [ERROR] Could not create or use the .venv virtual environment.
echo         Delete the .venv folder if it is broken, then run this file again.
pause
exit /b 1

:pip_failed
echo.
echo [ERROR] pip install failed.
echo         Check your internet connection and free disk space, then retry.
echo         If you are behind a slow network, set a mirror first, for example:
echo           pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple
pause
exit /b 1

:export_failed
echo.
echo [ERROR] Exporting training data failed.
echo         See the messages above. Check that the memory folder is readable.
pause
exit /b 1

:train_failed
echo.
echo [ERROR] Training failed.
echo         Common causes: not enough GPU memory, run "finetune.bat --4bit";
echo         wrong PyTorch / CUDA version; or not enough free disk space.
echo         See the messages above for details.
pause
exit /b 1
