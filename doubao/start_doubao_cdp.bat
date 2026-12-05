@echo off
rem 启动豆包并开启 CDP 调试端口（Orca 的豆包智能体靠这个端口驱动它）。
rem 豆包没有环境变量开关，只认命令行参数；不带参数启动的话 Orca 里连不上。
start "" "D:\doubao\app\Doubao.exe" --remote-debugging-port=9222
