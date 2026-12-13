import asyncio
import logging
import PIL.Image
import PIL.ImageDraw
import PIL.ImageFont
import os

# CRC8 table
CRC8_TABLE = (
    0x00, 0x07, 0x0e, 0x09, 0x1c, 0x1b, 0x12, 0x15, 0x38, 0x3f, 0x36, 0x31,
    0x24, 0x23, 0x2a, 0x2d, 0x70, 0x77, 0x7e, 0x79, 0x6c, 0x6b, 0x62, 0x65,
    0x48, 0x4f, 0x46, 0x41, 0x54, 0x53, 0x5a, 0x5d, 0xe0, 0xe7, 0xee, 0xe9,
    0xfc, 0xfb, 0xf2, 0xf5, 0xd8, 0xdf, 0xd6, 0xd1, 0xc4, 0xc3, 0xca, 0xcd,
    0x90, 0x97, 0x9e, 0x99, 0x8c, 0x8b, 0x82, 0x85, 0xa8, 0xaf, 0xa6, 0xa1,
    0xb4, 0xb3, 0xba, 0xbd, 0xc7, 0xc0, 0xc9, 0xce, 0xdb, 0xdc, 0xd5, 0xd2,
    0xff, 0xf8, 0xf1, 0xf6, 0xe3, 0xe4, 0xed, 0xea, 0xb7, 0xb0, 0xb9, 0xbe,
    0xab, 0xac, 0xa5, 0xa2, 0x8f, 0x88, 0x81, 0x86, 0x93, 0x94, 0x9d, 0x9a,
    0x27, 0x20, 0x29, 0x2e, 0x3b, 0x3c, 0x35, 0x32, 0x1f, 0x18, 0x11, 0x16,
    0x03, 0x04, 0x0d, 0x0a, 0x57, 0x50, 0x59, 0x5e, 0x4b, 0x4c, 0x45, 0x42,
    0x6f, 0x68, 0x61, 0x66, 0x73, 0x74, 0x7d, 0x7a, 0x89, 0x8e, 0x87, 0x80,
    0x95, 0x92, 0x9b, 0x9c, 0xb1, 0xb6, 0xbf, 0xb8, 0xad, 0xaa, 0xa3, 0xa4,
    0xf9, 0xfe, 0xf7, 0xf0, 0xe5, 0xe2, 0xeb, 0xec, 0xc1, 0xc6, 0xcf, 0xc8,
    0xdd, 0xda, 0xd3, 0xd4, 0x69, 0x6e, 0x67, 0x60, 0x75, 0x72, 0x7b, 0x7c,
    0x51, 0x56, 0x5f, 0x58, 0x4d, 0x4a, 0x43, 0x44, 0x19, 0x1e, 0x17, 0x10,
    0x05, 0x02, 0x0b, 0x0c, 0x21, 0x26, 0x2f, 0x28, 0x3d, 0x3a, 0x33, 0x34,
    0x4e, 0x49, 0x40, 0x47, 0x52, 0x55, 0x5c, 0x5b, 0x76, 0x71, 0x78, 0x7f,
    0x6a, 0x6d, 0x64, 0x63, 0x3e, 0x39, 0x30, 0x37, 0x22, 0x25, 0x2c, 0x2b,
    0x06, 0x01, 0x08, 0x0f, 0x1a, 0x1d, 0x14, 0x13, 0xae, 0xa9, 0xa0, 0xa7,
    0xb2, 0xb5, 0xbc, 0xbb, 0x96, 0x91, 0x98, 0x9f, 0x8a, 0x8d, 0x84, 0x83,
    0xde, 0xd9, 0xd0, 0xd7, 0xc2, 0xc5, 0xcc, 0xcb, 0xe6, 0xe1, 0xe8, 0xef,
    0xfa, 0xfd, 0xf4, 0xf3
)

def crc8(data):
    crc = 0
    for byte in data:
        crc = CRC8_TABLE[(crc ^ byte) & 0xFF]
    return crc & 0xFF

def format_message(command, data):
    data = [0x51, 0x78] + [command] + [0x00] + [len(data)] + [0x00] + data + [crc8(data)] + [0xFF]
    return data

def printer_short(i):
    return [i & 0xFF, (i >> 8) & 0xFF]

# Commands
CMD_RETRACT_PAPER = 0xA0
CMD_FEED_PAPER = 0xA1
CMD_DRAW_BITMAP = 0xA2
CMD_GET_DEV_STATE = 0xA3
CMD_CONTROL_LATTICE = 0xA6
CMD_GET_DEV_INFO = 0xA8
CMD_OTHER_FEED_PAPER = 0xBD
CMD_DRAWING_MODE = 0xBE
CMD_SET_ENERGY = 0xAF
CMD_SET_QUALITY = 0xA4

PRINT_LATTICE = [0xAA, 0x55, 0x17, 0x38, 0x44, 0x5F, 0x5F, 0x5F, 0x44, 0x38, 0x2C]
FINISH_LATTICE = [0xAA, 0x55, 0x17, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x17]
XOFF = (0x51, 0x78, 0xAE, 0x01, 0x01, 0x00, 0x10, 0x70, 0xFF)
XON = (0x51, 0x78, 0xAE, 0x01, 0x01, 0x00, 0x00, 0x00, 0xFF)

ENERGY = {
    0: printer_short(8000),
    1: printer_short(12000),
    2: printer_short(17500)
}

PRINTER_WIDTH = 384
IMG_PRINT_SPEED = [0x23]
BLANK_SPEED = [0x19]

PRINTER_CHARACTERISTIC = "0000AE01-0000-1000-8000-00805F9B34FB"
NOTIFY_CHARACTERISTIC = "0000AE02-0000-1000-8000-00805F9B34FB"

class ThermalPrinter:
    def __init__(self, name="MX10", address=None, debug=False):
        self.name = name
        self.address = address
        self.debug = debug
        self.device = None
        self.packet_length = 60
        self.throttle = 0.01
        self.feed_lines = 112
        self.header_lines = 0
        self.scale_feed = False
        self.contrast = 1

    def detect_printer(self, detected, advertisement_data):
        if self.debug:
            print(f"Scanned: {detected.name} ({detected.address}) RSSI: {advertisement_data.rssi}")
        if self.address:
            cut_addr = detected.address.replace(":", "")[-(len(self.address)):].upper()
            if cut_addr != self.address:
                return
        if detected.name == self.name:
            self.device = detected

    def notification_handler(self, sender, data):
        if self.debug:
            print("{0}: [ {1} ]".format(sender, " ".join("{:02X}".format(x) for x in data)))
        
        if tuple(data) == XOFF:
            print("ERROR: printer data overrun!")
            return
        
        if data[2] == CMD_GET_DEV_STATE:
            if self.debug:
                print(f"Status Response: {data.hex()}")
                status_byte = data[6] if len(data) > 6 else 0
                print(f"Status Byte (Idx 6): {status_byte:08b}")
                if status_byte & 0b1: print("Status: No Paper")
                if status_byte & 0b10: print("Status: Paper Positions Open")
                if status_byte & 0b100: print("Status: Overheating")
                if status_byte & 0b1000: print("Warning: Low Battery")

    def request_status(self):
        return format_message(CMD_GET_DEV_STATE, [0x00])

    def blank_paper(self, lines):
        blank_commands = format_message(CMD_OTHER_FEED_PAPER, BLANK_SPEED)
        count = lines
        while count:
            feed = min(count, 0xFF)
            blank_commands += format_message(CMD_FEED_PAPER, printer_short(feed))
            count = count - feed
        return blank_commands

    def printed_image_size(self, image):
        width, height = image.size
        if width > PRINTER_WIDTH:
            return PRINTER_WIDTH, max(1, int(height * (PRINTER_WIDTH / width)))
        if width < PRINTER_WIDTH // 2:
            scale = PRINTER_WIDTH // width
            return width * scale, height * scale
        return width, height

    def resize_for_print(self, image):
        print_size = self.printed_image_size(image)
        if print_size == image.size:
            return image
        resample = PIL.Image.NEAREST if print_size[0] > image.width else None
        return image.resize(print_size, resample=resample)

    def render_image(self, img):
        cmdqueue = []
        cmdqueue += format_message(CMD_SET_QUALITY, [0x33])
        cmdqueue += format_message(CMD_CONTROL_LATTICE, PRINT_LATTICE)
        cmdqueue += format_message(CMD_SET_ENERGY, ENERGY[self.contrast])
        cmdqueue += format_message(CMD_DRAWING_MODE, [0])
        cmdqueue += format_message(CMD_OTHER_FEED_PAPER, IMG_PRINT_SPEED)

        header_l = self.header_lines
        original_width = img.width
        img = self.resize_for_print(img)
        if self.scale_feed:
            header_l = int(header_l * (img.width / original_width))
        
        img = img.convert("RGB")
        img = img.convert("1")
        
        if img.width < PRINTER_WIDTH:
            pad_amount = (PRINTER_WIDTH - img.width) // 2
            padded_image = PIL.Image.new("1", (PRINTER_WIDTH, img.height), 1)
            padded_image.paste(img, box=(pad_amount, 0))
            img = padded_image

        if header_l:
            cmdqueue += self.blank_paper(header_l)

        for y in range(0, img.height):
            bmp = []
            bit = 0
            for x in range(0, img.width):
                if bit % 8 == 0:
                    bmp += [0x00]
                bmp[int(bit / 8)] >>= 1
                if not img.getpixel((x, y)):
                    bmp[int(bit / 8)] |= 0x80
                else:
                    bmp[int(bit / 8)] |= 0
                bit += 1
            cmdqueue += format_message(CMD_DRAW_BITMAP, bmp)

        cmdqueue += format_message(CMD_CONTROL_LATTICE, FINISH_LATTICE)
        return cmdqueue

    def render_text_to_image(self, text_content, font_path=None):
        if not font_path:
            font_path = os.path.join(os.path.dirname(__file__), "fonts", "Consolas.ttf")
        font_size = 40
        try:
            font = PIL.ImageFont.truetype(font_path, font_size)
        except IOError:
            print(f"Warning: Could not load font at {font_path}, using default.")
            font = PIL.ImageFont.load_default()

        dummy_draw = PIL.ImageDraw.Draw(PIL.Image.new("1", (1, 1)))
        bbox = dummy_draw.textbbox((0, 0), text_content, font=font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        
        img_width = max(PRINTER_WIDTH, text_width + 20)
        img_height = text_height + 20
        
        image = PIL.Image.new("RGB", (img_width, img_height), (255, 255, 255))
        draw = PIL.ImageDraw.Draw(image)
        draw.text((10, 10), text_content, font=font, fill=(0, 0, 0))
        return image

    async def print_data(self, data):
        from bleak import BleakClient, BleakScanner
        from bleak.exc import BleakError

        if self.debug:
            print("Starting scan for printer...")
        scanner = BleakScanner(detection_callback=self.detect_printer)
        await scanner.start()
        for x in range(50):
            await asyncio.sleep(0.1)
            if self.device:
                if self.debug:
                    print(f"Device found: {self.device.name} ({self.device.address})")
                break
        await scanner.stop()
        if self.debug:
            print("Scan stopped.")

        if not self.device:
            raise BleakError(f"The printer {self.name} was not found.")

        if self.debug:
            print(f"Connecting to {self.device.address}...")
        
        async with BleakClient(self.device) as client:
            if self.debug:
                print(f"Connected to {client.address}. MTU: {client.mtu_size}")
            
            await client.start_notify(NOTIFY_CHARACTERISTIC, self.notification_handler)

            total_bytes = len(data)
            sent_bytes = 0
            
            while data:
                chunk = data[:self.packet_length]
                await client.write_gatt_char(PRINTER_CHARACTERISTIC, bytearray(chunk))
                data = data[self.packet_length:]
                sent_bytes += len(chunk)
                if self.throttle is not None:
                    await asyncio.sleep(self.throttle)
            
            if self.debug:
                print(f"Finished sending {sent_bytes} bytes.")
