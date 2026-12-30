"""Local QR reader for clean, axis-aligned screen captures (Model 2).
Use ZXing when installed for perspective and error correction.
"""
import re
from PyQt6.QtGui import QImage
from PyQt6.QtCore import Qt

# ISO 18004 error correction codewords per block and block count, indexed by
# version (1..40), rows in format-bit order M, L, H, Q.
ECC = (
    (0,10,16,26,18,24,16,18,22,22,26,30,22,22,24,24,28,28,26,26,26,26,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28,28),
    (0,7,10,15,20,26,18,20,24,30,18,20,24,26,30,22,24,28,30,28,28,28,28,30,30,26,28,30,30,30,30,30,30,30,30,30,30,30,30,30,30),
    (0,17,28,22,16,22,28,26,26,24,28,24,28,22,24,24,30,28,28,26,28,30,24,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30,30),
    (0,13,22,18,26,18,24,18,22,20,24,28,26,24,20,30,24,28,28,26,30,28,30,30,30,30,28,30,30,30,30,30,30,30,30,30,30,30,30,30,30))
BLOCKS = (
    (0,1,1,1,2,2,4,4,4,5,5,5,8,9,9,10,10,11,13,14,16,17,17,18,20,21,23,25,26,28,29,31,33,35,37,38,40,43,45,47,49),
    (0,1,1,1,1,1,2,2,2,2,4,4,4,4,4,6,6,6,6,7,8,8,9,9,10,12,12,12,13,14,15,16,17,18,19,19,20,21,22,24,25),
    (0,1,1,2,4,4,4,5,6,8,8,11,11,16,16,18,16,19,21,25,25,25,34,30,32,35,37,40,42,45,48,51,54,57,60,63,66,70,74,77,81),
    (0,1,1,2,2,4,4,6,6,8,8,8,10,12,16,12,17,16,18,21,20,23,23,25,27,29,34,34,35,38,40,43,45,48,51,53,56,59,62,65,68))
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"


def centers(line):
    # Finder scan line: dark/light/dark/light/dark, ratio 1:1:3:1:1.
    runs = [m.span() for m in re.finditer(b'\x01+', line)]
    for (a,b), (c,d), (e,f) in zip(runs, runs[1:], runs[2:]):
        unit = (f-a)/7
        if abs(d-c-3*unit) <= unit and all(abs(x-unit) <= unit*.65 for x in (b-a,c-b,e-d,f-e)):
            yield (c+d)/2, unit


def matrices(data, stride, w, h):
    found = []
    for y in range(0, h, max(1, h//600)):
        for cx, size in centers(data[y*stride:y*stride+w]):
            x = int(cx)
            if any(abs(cx-a)<2*s and abs(y-b)<2*s for a,b,s in found):
                continue
            start = max(0, y-int(6*size))
            column = data[start*stride+x:(y+int(6*size)+1)*stride+x:stride]
            for cy, sy in centers(column):
                cy += start
                if abs(cy-y) <= 1.7*size and abs(sy-size)<.4*size:
                    found.append((cx, cy, (sy+size)/2))
                    break
        if len(found)>60:
            break
    for x,y,s in found:
        for right,b,t in found:
            if right-x<10*s or abs(b-y)>s or abs(t-s)>.4*s:
                continue
            for a,bottom,u in found:
                if abs(a-x)>s or abs(bottom-y-right+x)>2*s or abs(u-s)>.4*s:
                    continue
                estimate = round(((right-x)*3/(s+t+u)-10)/4)
                for v in (estimate, estimate-1, estimate+1):
                    if not 1<=v<=40:
                        continue
                    n = 17+4*v
                    xs = [int(x+(i-3)*(right-x)/(n-7)) for i in range(n)]
                    ys = [int(y+(i-3)*(bottom-y)/(n-7)) for i in range(n)]
                    if min(xs[0],ys[0])>=0 and xs[-1]<w and ys[-1]<h:
                        yield [[data[j*stride+i] for i in xs] for j in ys]


def codewords(m):
    n = len(m)
    v = (n-17)//4
    fmt = sum(m[y][x]<<i for i,(x,y) in enumerate(
        [(8,i) for i in range(6)]+[(8,7),(8,8),(7,8)]+[(i,8) for i in reversed(range(6))])) ^ 0x5412
    check = fmt
    for i in range(14,9,-1):
        if check>>i & 1:
            check ^= 0x537 << (i-10)
    if check:
        raise ValueError
    level, mask = fmt>>13, (fmt>>10)&7
    reserved = set()
    def mark(x,y,w,h):
        reserved.update((i,j) for i in range(x,x+w) for j in range(y,y+h))
    mark(0,0,9,9)
    mark(n-8,0,8,9)
    mark(0,n-8,9,8)
    mark(6,0,1,n)
    mark(0,6,n,1)
    if v>=7:
        mark(n-11,0,3,6)
        mark(0,n-11,6,3)
    if v>1:
        count = v//7+2
        step = 26 if v==32 else ((v*4+count*2+1)//(2*count-2))*2
        points = [6]+[n-7-i*step for i in range(count-1)]
        for x in points:
            for y in points:
                if (x,y) not in ((6,6),(6,n-7),(n-7,6)):
                    mark(x-2,y-2,5,5)
    bits = []
    for col in range(n-1,0,-2):
        right = col if col>6 else col-1
        for row in range(n):
            y = row if (n-1-col)%4 else n-1-row
            for x in (right,right-1):
                if (x,y) in reserved:
                    continue
                p = x*y
                invert = ((x+y)%2,y%2,x%3,(x+y)%3,(y//2+x//3)%2,
                          p%2+p%3,(p%2+p%3)%2,((x+y)%2+p%3)%2)[mask]==0
                bits.append(m[y][x]^invert)
    raw = bytes(sum(b<<(7-j) for j,b in enumerate(bits[i:i+8])) for i in range(0,len(bits)-7,8))
    count, ecc = BLOCKS[level][v], ECC[level][v]
    length, extra = divmod(len(raw), count)
    blocks = [bytearray() for _ in range(count)]
    stream = iter(raw)
    for i in range(length+1):
        for j,block in enumerate(blocks):
            if i!=length-ecc or j>=count-extra:
                block.append(next(stream))
    # Reject damaged symbols instead of offering a corrupted URL.
    for block in blocks:
        parity = weighted = 0
        for byte in block:
            parity ^= byte
            weighted = (weighted<<1) ^ (0x11d if weighted&128 else 0) ^ byte
        if parity or weighted:
            raise ValueError
    return b''.join(b[:-ecc] for b in blocks)


def payload(raw, version):
    bits = ''.join(f'{b:08b}' for b in raw)
    pos = 0
    def take(n):
        nonlocal pos
        pos += n
        if pos>len(bits):
            raise ValueError
        return int(bits[pos-n:pos],2)
    result = []
    group = int(version>=10)+int(version>=27)
    while pos+4<=len(bits):
        mode = take(4)
        if not mode:
            break
        if mode==7 and take(8)==26:
            continue
        if mode==4:
            result.append(bytes(take(8) for _ in range(take(8 if group==0 else 16))).decode())
        elif mode==2:
            size = take(9+group*2)
            for _ in range(size//2):
                a,b = divmod(take(11),45)
                result.extend((ALPHABET[a], ALPHABET[b]))
            if size%2:
                result.append(ALPHABET[take(6)])
        elif mode==1:
            size = take(10+group*2)
            while size:
                n = min(size,3)
                result.append(str(take(n*3+1)).zfill(n))
                size -= n
        else:
            raise ValueError
    return ''.join(result)


def decode(image):
    try:
        import zxingcpp
        code = zxingcpp.read_barcode(image, formats=zxingcpp.BarcodeFormat.QRCode)
        if code:
            return code.text
    except (ImportError, TypeError, RuntimeError):
        pass
    if max(image.width(),image.height())>1800:
        image = image.scaled(1800,1800,Qt.AspectRatioMode.KeepAspectRatio)
    img = image.convertToFormat(QImage.Format.Format_Grayscale8)
    data = img.constBits().asstring(img.sizeInBytes()).translate(bytes(int(i<128) for i in range(256)))
    for m in matrices(data,img.bytesPerLine(),img.width(),img.height()):
        try:
            text = payload(codewords(m),(len(m)-17)//4)
            if text:
                return text
        except (ValueError, IndexError):
            continue
    return ""

