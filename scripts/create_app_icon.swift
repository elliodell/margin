import AppKit
let size = 1024
let cg = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: size * 4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
cg.setFillColor(NSColor(red: 37/255, green: 39/255, blue: 53/255, alpha: 1).cgColor)
cg.fill(CGRect(x: 0, y: 0, width: size, height: size))
cg.scaleBy(x: Double(size)/192, y: Double(size)/192)
cg.setFillColor(NSColor(red: 209/255, green: 238/255, blue: 133/255, alpha: 1).cgColor)
cg.move(to: CGPoint(x: 65, y: 147)); cg.addLine(to: CGPoint(x: 65, y: 42)); cg.addLine(to: CGPoint(x: 96, y: 61)); cg.addLine(to: CGPoint(x: 127, y: 42)); cg.addLine(to: CGPoint(x: 127, y: 147)); cg.closePath(); cg.fillPath()
let bitmap = NSBitmapImageRep(cgImage: cg.makeImage()!)
try bitmap.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
