"""验证曝光/增益/光源/对焦四类控制：写入->回读->恢复原值。"""
import os
import sys, time
sys.path.insert(0, '.')
from hikvx500 import VX500Camera, discover

discover(1.0)
c = VX500Camera(os.environ.get('HIKVX500_HOST'), timeout=1.2, retries=2)
c.open()
print('genicam', len(c.genicam))

results = []

def check(group, name, newval):
    try:
        old = c.get(name)
        # 若新旧相同，换一个明显不同的值
        if isinstance(newval, (int, float)) and not isinstance(newval, bool):
            if abs(float(old) - float(newval)) < 1e-6:
                newval = newval + max(1, abs(newval) * 0.2)
        elif old == newval:
            # 枚举/字符串：选另一个值
            fi = c.feature_info(name)
            alts = [v for v in fi.enum_values if v != old]
            newval = alts[0] if alts else newval
        c.set(name, newval)
        time.sleep(0.15)
        now = c.get(name)
        ok = (now == newval) if not isinstance(newval, float) else abs(now - newval) < 0.02
        c.set(name, old)
        time.sleep(0.1)
        restored = c.get(name)
        results.append((group, name, ok))
        print('  [%s] %-16s old=%-12s set=%-12s -> %-12s %s restore=%s' %
              (group, name, old, newval, now, 'OK' if ok else 'FAIL', restored))
    except Exception as e:
        results.append((group, name, False))
        print('  [%s] %-16s ERROR %s: %s' % (group, name, type(e).__name__, e))

print('\n===== 曝光 =====')
check('曝光', 'ExposureTime', 12000)
check('曝光', 'ExposureAuto', 'once')

print('\n===== 增益 =====')
check('增益', 'Gain', 4.0)
check('增益', 'GainMode', 'once')

print('\n===== 光源（瞄准灯） =====')
check('光源', 'AimingLight', 'off')

print('\n===== 对焦 =====')
check('对焦', 'FocusPositive', 500)
check('对焦', 'FocusStep', 80)
# AutoFocus 是一次性命令，执行后读 FocusState
try:
    before = c.get('FocusState')
    ok = c.execute('AutoFocus')
    time.sleep(0.5)
    after = c.get('FocusState')
    print('  [对焦] AutoFocus  executed=%s FocusState %s -> %s' % (ok, before, after))
except Exception as e:
    print('  [对焦] AutoFocus  ERROR %s: %s' % (type(e).__name__, e))

print('\n===== 汇总 =====')
n_ok = sum(1 for r in results if r[2])
print('%d/%d 写入生效' % (n_ok, len(results)))
c.close()
