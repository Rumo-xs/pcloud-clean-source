import struct
import zlib

def create_png(width, height, r, g, b, a=255):
    signature = b'\x89PNG\r\n\x1a\n'
    
    def crc32(data):
        crc = 0xFFFFFFFF
        table = []
        for i in range(256):
            c = i
            for j in range(8):
                c = (c & 1) and (0xEDB88320 ^ (c >> 1)) or (c >> 1)
            table.append(c)
        for byte in data:
            crc = table[(crc ^ byte) & 0xFF] ^ (crc >> 8)
        return (crc ^ 0xFFFFFFFF) & 0xFFFFFFFF
    
    def make_chunk(chunk_type, data):
        length = struct.pack('>I', len(data))
        crc_data = chunk_type + data
        crc = struct.pack('>I', crc32(crc_data))
        return length + chunk_type + data + crc
    
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    
    raw_data = []
    for y in range(height):
        raw_data.append(0)
        for x in range(width):
            cx, cy = width / 2, height / 2
            dist = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            max_dist = min(width, height) / 2 * 0.8
            if dist <= max_dist:
                raw_data.extend([r, g, b, a])
            else:
                raw_data.extend([0, 0, 0, 0])
    
    compressed = zlib.compress(bytes(raw_data))
    
    png_data = signature
    png_data += make_chunk(b'IHDR', ihdr)
    png_data += make_chunk(b'IDAT', compressed)
    png_data += make_chunk(b'IEND', b'')
    
    return png_data

icon_192 = create_png(192, 192, 59, 130, 246)
icon_512 = create_png(512, 512, 59, 130, 246)

with open('icon-192.png', 'wb') as f:
    f.write(icon_192)

with open('icon-512.png', 'wb') as f:
    f.write(icon_512)

print('Icons generated successfully!')