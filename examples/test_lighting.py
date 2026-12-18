"""验证 VX500 多路光源的单独控制：LightingSelect 逐路选通 + Enable/Duration/FlashMode。"""
import os
import sys, time
sys.path.insert(0, '.')
from hikvx500 import VX500Camera, discover

discover(1.0)
c = VX500Camera(os.environ.get('HIKVX500_HOST'), timeout=1.2, retries=2)
c.open()
print('genicam', len(c.genicam))

print('\n=== 光源控制节点当前值 ===')
for n in ['LightingSelect', 'LightingEnable', 'LightingDuration', 'LightingFlashDelay',
          'LightOnTime', 'FlashMode', 'AimingLight']:
    try:
        print('  %-20s = %s' % (n, c.get(n)))
    except Exception as e:
        print('  %-20s ERR %s' % (n, e))

print('\n=== 逐路选通验证（写入->回读）===')
sel_list = ['up', 'down', 'left', 'right', 'left_up', 'left_down',
            'right_up', 'right_down', 'mid', 'all']
for s in sel_list:
    try:
        c.set('LightingSelect', s)
        time.sleep(0.06)
        now = c.get('LightingSelect')
        print('  select %-12s -> %-12s %s' % (s, now, 'OK' if now == s else 'FAIL'))
    except Exception as e:
        print('  select %-12s ERR %s: %s' % (s, type(e).__name__, e))

print('\n=== 使能/时长/模式验证 ===')
def rw(name, new):
    try:
        old = c.get(name)
        c.set(name, new)
        time.sleep(0.06)
        now = c.get(name)
        c.set(name, old)
        print('  %-18s %s -> %s %s (restored)' % (name, new, now, 'OK' if now == new else 'FAIL'))
    except Exception as e:
        print('  %-18s ERR %s: %s' % (name, type(e).__name__, e))

rw('LightingEnable', True)
rw('LightingDuration', 500)
rw('LightingFlashDelay', 100)
rw('FlashMode', 'flash_long')
rw('AimingLight', 'on')

print('\n=== 恢复初始选择 ===')
c.set('LightingSelect', 'all')
c.close()
