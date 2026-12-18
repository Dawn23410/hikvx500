"""探测 VX500 各类控制节点的地址/类型/当前值，找出曝光/增益/光源/对焦的可控节点。"""
import os
import sys, time
sys.path.insert(0, '.')
from hikvx500 import VX500Camera, discover

discover(1.0)
c = VX500Camera(os.environ.get('HIKVX500_HOST'), timeout=1.2, retries=2)
c.open()
g = c.genicam
print('nodes', len(g))

# 分类关键词
GROUPS = {
    '曝光': ['ExposureTime', 'ExposureAuto', 'ExposureMode', 'ExposureMin', 'ExposureMax'],
    '增益': ['Gain', 'GainAuto', 'GainRaw'],
    '光源': ['AimingLight', 'LightSource', 'Strobe', 'DigitalIO', 'LineSelector',
             'LineMode', 'LineSource', 'Illuminate', 'TriggerStrobe'],
    '对焦': ['Focus', 'AutoFocus'],
}

def readable_features(g):
    """返回所有有寄存器地址、非 _Reg/_Addr 内部节点的顶层特性名。"""
    out = []
    for name, nt in g.node_types.items():
        if name.endswith(('_Reg', 'Reg', '_RegAddr', '_Addr', '_Int', '_Float', '_Inq',
                          '_InqPresenceFao', '_Available', 'Inq_Reg')):
            continue
        fi = g.feature_info(name)
        if fi.address is not None:
            out.append((name, nt, fi.address, fi.length))
    return out

feats = readable_features(g)
print('readable top-level features', len(feats))

for grp, kws in GROUPS.items():
    print('\n===== %s =====' % grp)
    seen = set()
    for name, nt, addr, ln in feats:
        if any(k.lower() in name.lower() for k in kws) and name not in seen:
            seen.add(name)
            try:
                v = c.get(name)
                vs = repr(v)[:40]
            except Exception as e:
                vs = 'ERR:%s' % type(e).__name__
            print('  %-34s %-12s @0x%08x len=%-2d = %s' % (name, nt, addr, ln, vs))
        if len(seen) >= 14:
            break

c.close()
