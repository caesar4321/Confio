import UIKit
import UserNotifications

final class NotificationService: UNNotificationServiceExtension {
    private let faces: Set<String> = ["happy", "listening", "working", "review", "concerned", "thinking", "idle"]

    override func didReceive(_ request: UNNotificationRequest,
                             withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void) {
        let original = request.content
        var result = original
        defer { contentHandler(result) }

        // Synchronous local assets only. Any failure leaves the original alert intact.
        guard original.userInfo["notification_type"] as? String == "SYSTEM",
              let face = original.userInfo["fio_face"] as? String, faces.contains(face),
              let asset = Bundle.main.url(forResource: face, withExtension: "png"),
              let sheet = UIImage(contentsOfFile: asset.path)?.cgImage,
              let frame = sheet.cropping(to: CGRect(x: 0, y: 0, width: sheet.height, height: sheet.height)),
              let png = UIImage(cgImage: frame).pngData(),
              let copy = original.mutableCopy() as? UNMutableNotificationContent else { return }

        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".png")
        do {
            try png.write(to: url, options: .atomic)
            copy.attachments = [try UNNotificationAttachment(identifier: "fio", url: url)]
            result = copy
        } catch {
            try? FileManager.default.removeItem(at: url)
        }
    }
}
