#!/usr/bin/env python3
import argparse
import asyncio
import logging
import PIL.Image
from printer_driver import ThermalPrinter

async def main():
    parser = argparse.ArgumentParser(
        description="Prints a given image or text to a GB01 thermal printer.")
    name_args = parser.add_mutually_exclusive_group(required=True)
    name_args.add_argument("filename", nargs='?',
                           help="file name of an image to print")
    name_args.add_argument("-e", "--eject",
                           help="don't print an image, just feed some blank paper",
                           action="store_true")
    name_args.add_argument("-x", "--text",
                           help="text string to print instead of an image file")
    
    feed_args = parser.add_mutually_exclusive_group()
    feed_args.add_argument("-E", "--no-eject",
                           help="don't feed blank paper after printing the image",
                           action="store_true")
    feed_args.add_argument("-f", "--feed", type=int, default=112, metavar="LINES",
                           help="amount of blank paper to feed (default: 112)")
    
    parser.add_argument("--header", type=int, metavar="LINES",
                        help="feed blank paper before printing the image")
    parser.add_argument("--scale-feed",
                        help="adjust blank paper feed proportionately when resizing image",
                        action="store_true")
    
    contrast_args = parser.add_mutually_exclusive_group()
    contrast_args.add_argument("-l", "--light",
                               help="use less energy for light contrast",
                               action="store_const", dest="contrast", const=0)
    contrast_args.add_argument("-m", "--medium",
                               help="use moderate energy for moderate contrast",
                               action="store_const", dest="contrast", const=1)
    contrast_args.add_argument("-d", "--dark",
                               help="use more energy for high contrast",
                               action="store_const", dest="contrast", const=2)
    
    parser.add_argument("-A", "--address",
                        help="MAC address of printer in hex (rightmost digits, colons optional)")
    parser.add_argument("-D", "--debug",
                        help="output notifications received from printer, in hex",
                        action="store_true")
    parser.add_argument("-n", "--name", default="MX10",
                        help="device name of printer (default: MX10)")
    
    throttle_args = parser.add_mutually_exclusive_group()
    throttle_args.add_argument("-t", "--throttle", type=float, default=0.01, metavar="SECONDS",
                               help="delay between sending command queue packets (default: 0.01)",)
    throttle_args.add_argument("-T", "--no-throttle",
                               help="don't wait while sending data",
                               action="store_const", dest="throttle", const=None)
    
    parser.add_argument("-p", "--packetsize", type=int, default=60, metavar="BYTES",
                        help="length of a command queue packet (default: 60)")

    args = parser.parse_args()
    
    if args.debug:
        logging.basicConfig(level=logging.DEBUG)

    printer = ThermalPrinter(name=args.name, address=args.address, debug=args.debug)
    
    if args.contrast is not None:
        printer.contrast = args.contrast
    
    printer.throttle = args.throttle
    printer.packet_length = args.packetsize
    printer.feed_lines = args.feed
    if args.header:
        printer.header_lines = args.header
    printer.scale_feed = args.scale_feed

    print_data = printer.request_status()
    
    if not args.eject:
        image = None
        if args.text:
            image = printer.render_text_to_image(args.text)
        elif args.filename:
            image = PIL.Image.open(args.filename)
        
        if image:
            print_data += printer.render_image(image)
            
    if not args.no_eject:
        print_data += printer.blank_paper(printer.feed_lines)

    await printer.print_data(print_data)

if __name__ == "__main__":
    asyncio.run(main())