import SwiftUI
import UIKit

struct BookTextView: UIViewRepresentable {
    let book: Book
    @ObservedObject var player: NarrationPlayer
    var onHighlight: (Int, Range<Int>) -> Void
    var onListen: (Int, Int) -> Void
    var onSuspendFollowing: () -> Void
    var jump: Highlight?
    var jumpRevision: Int

    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeUIView(context: Context) -> UITextView {
        let view = UITextView(usingTextLayoutManager: false)
        view.layoutManager.allowsNonContiguousLayout = true
        view.isEditable = false; view.isSelectable = true
        view.backgroundColor = .clear
        view.textContainerInset = UIEdgeInsets(top: 24, left: 18, bottom: 80, right: 18)
        view.textContainer.lineFragmentPadding = 0
        view.delegate = context.coordinator
        view.accessibilityIdentifier = "bookText"
        let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.listenDoubleTap(_:)))
        tap.numberOfTapsRequired = 2
        tap.cancelsTouchesInView = true; tap.delegate = context.coordinator; view.addGestureRecognizer(tap)
        // Let scrolling win before considering either touch part of a double-tap.
        tap.require(toFail: view.panGestureRecognizer)
        view.accessibilityHint = "Double-tap a passage to listen from there. Touch and hold to select text."
        context.coordinator.view = view
        context.coordinator.load(book)
        return view
    }
    func updateUIView(_ view: UITextView, context: Context) {
        let coordinator = context.coordinator; coordinator.parent = self
        if coordinator.bookID != book.id { coordinator.load(book) }
        coordinator.markHighlights(book.highlights)
        coordinator.markSpoken(chapter: player.chapter, word: player.wordIndex.flatMap { player.timing?.words[$0] })
        if jumpRevision != coordinator.jumpRevision, let jump {
            coordinator.jumpRevision = jumpRevision
            if let range = coordinator.range(chapter: jump.chapter, first: jump.charStart, last: jump.charEnd) { coordinator.show(range, force: true) }
        } else if player.follow && view.selectedRange.length == 0 && !view.isDragging && !view.isDecelerating {
            if let spoken = coordinator.spoken { coordinator.show(spoken, force: coordinator.seekRevision != player.seekRevision) }
            else if coordinator.seekRevision != player.seekRevision, let section = coordinator.sections[safe: player.chapter] { coordinator.show(NSRange(location: section.start, length: min(1, section.length)), force: true) }
            coordinator.seekRevision = player.seekRevision
        }
    }
    final class Coordinator: NSObject, UITextViewDelegate, UIGestureRecognizerDelegate {
        var parent: BookTextView
        weak var view: UITextView?
        var bookID = ""
        struct Section { let start: Int; let length: Int; let offsets: TextOffsets }
        var sections: [Section] = []
        var highlights: [Highlight] = []
        var spoken: NSRange?
        var seekRevision = -1, jumpRevision = -1
        private var lastScroll = Date.distantPast
        init(_ parent: BookTextView) { self.parent = parent }
        func load(_ book: Book) {
            guard let view else { return }
            bookID = book.id; sections = []; highlights = []; spoken = nil
            let body = NSMutableAttributedString(string: "")
            let title = UIFont.preferredFont(forTextStyle: .title1)
            body.append(NSAttributedString(string: book.title + "\n" + book.author + "\n\n", attributes: [.font: title, .foregroundColor: UIColor.label]))
            let style = NSMutableParagraphStyle(); style.lineSpacing = 7; style.paragraphSpacing = 15
            let font = UIFont(descriptor: UIFont.preferredFont(forTextStyle: .body).fontDescriptor.withDesign(.serif)!, size: 21)
            for chapter in book.chapters {
                body.append(NSAttributedString(string: chapter.title + "\n\n", attributes: [.font: UIFont.preferredFont(forTextStyle: .headline), .foregroundColor: UIColor.secondaryLabel]))
                let offsets = TextOffsets(chapter.text)
                sections.append(Section(start: body.length, length: chapter.text.utf16.count, offsets: offsets))
                body.append(NSAttributedString(string: chapter.text, attributes: [.font: font, .paragraphStyle: style, .foregroundColor: UIColor.label]))
                body.append(NSAttributedString(string: "\n\n\n", attributes: [.font: font]))
            }
            view.attributedText = body; view.selectedRange = NSRange(location: 0, length: 0)
            markHighlights(book.highlights)
        }
        func range(chapter: Int, first: Int, last: Int) -> NSRange? {
            guard let section = sections[safe: chapter], first >= 0, last > first, last <= section.offsets.count else { return nil }
            let local = section.offsets.range(first, last)
            return NSRange(location: section.start + local.location, length: local.length)
        }
        func markHighlights(_ values: [Highlight]) {
            guard values != highlights, let view else { return }
            view.textStorage.beginEditing()
            for old in highlights { if let range = range(chapter: old.chapter, first: old.charStart, last: old.charEnd) { view.textStorage.removeAttribute(.backgroundColor, range: range) } }
            for value in values { if let range = range(chapter: value.chapter, first: value.charStart, last: value.charEnd) { view.textStorage.addAttribute(.backgroundColor, value: UIColor.systemYellow.withAlphaComponent(0.35), range: range) } }
            view.textStorage.endEditing(); highlights = values
        }
        func markSpoken(chapter: Int, word: Word?) {
            let next = word.flatMap { range(chapter: chapter, first: $0.charStart, last: $0.charEnd) }
            guard next != spoken, let view else { return }
            view.textStorage.beginEditing()
            if let spoken { view.textStorage.removeAttribute(.underlineStyle, range: spoken); view.textStorage.addAttribute(.foregroundColor, value: UIColor.label, range: spoken) }
            if let next { view.textStorage.addAttributes([.underlineStyle: NSUnderlineStyle.single.rawValue, .foregroundColor: UIColor.systemGreen], range: next) }
            view.textStorage.endEditing(); spoken = next
        }
        func show(_ range: NSRange, force: Bool = false) {
            guard let view, Date().timeIntervalSince(lastScroll) > 0.7 || force,
                  let start = view.position(from: view.beginningOfDocument, offset: range.location),
                  let end = view.position(from: start, offset: range.length), let textRange = view.textRange(from: start, to: end) else { return }
            let rect = view.firstRect(for: textRange)
            let visible = view.bounds.insetBy(dx: 0, dy: 70)
            if force || !visible.contains(rect) {
                view.scrollRangeToVisible(range)
                let y = max(-view.adjustedContentInset.top, min(rect.midY - view.bounds.height * 0.42, view.contentSize.height - view.bounds.height + view.adjustedContentInset.bottom))
                view.setContentOffset(CGPoint(x: 0, y: y), animated: !force)
                lastScroll = Date()
            }
        }
        func textView(_ textView: UITextView, editMenuForTextIn range: NSRange, suggestedActions: [UIMenuElement]) -> UIMenu? {
            guard range.length > 0 else { return nil }
            let highlight = UIAction(title: "Highlight", image: UIImage(systemName: "highlighter")) { [weak self] _ in
                guard let self else { return }
                for (chapter, section) in sections.enumerated() {
                    let overlap = NSIntersectionRange(range, NSRange(location: section.start, length: section.length))
                    guard overlap.length > 0 else { continue }
                    let first = section.offsets.scalar(at: overlap.location - section.start)
                    let last = section.offsets.scalar(at: NSMaxRange(overlap) - section.start)
                    if last > first { parent.onHighlight(chapter, first..<last) }
                }
                textView.selectedRange = NSRange(location: range.location, length: 0)
            }
            return UIMenu(children: [highlight] + suggestedActions)
        }
        func scrollViewWillBeginDragging(_ scrollView: UIScrollView) { parent.onSuspendFollowing() }
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            guard let view else { return false }
            return !view.isDragging && !view.isDecelerating
        }
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer) -> Bool { false }
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldBeRequiredToFailBy otherGestureRecognizer: UIGestureRecognizer) -> Bool {
            // Playback owns double-tap; the native long-press selection remains.
            (otherGestureRecognizer as? UITapGestureRecognizer)?.numberOfTapsRequired == 2
        }
        @objc func listenDoubleTap(_ recognizer: UITapGestureRecognizer) {
            guard let view, recognizer.state == .ended, !view.isDragging, !view.isDecelerating else { return }
            let location = recognizer.location(in: view)
            let point = CGPoint(x: location.x - view.textContainerInset.left, y: location.y - view.textContainerInset.top)
            let manager = view.layoutManager
            let glyph = manager.glyphIndex(for: point, in: view.textContainer)
            guard glyph < manager.numberOfGlyphs,
                  manager.boundingRect(forGlyphRange: NSRange(location: glyph, length: 1), in: view.textContainer)
                    .insetBy(dx: -3, dy: -3).contains(point) else { return }
            let index = manager.characterIndexForGlyph(at: glyph)
            if let (chapter, section) = sections.enumerated().first(where: { index >= $0.element.start && index < $0.element.start + $0.element.length }) {
                view.selectedRange = NSRange(location: index, length: 0)
                parent.onListen(chapter, section.offsets.scalar(at: index - section.start))
            }
        }
    }
}
extension Array {
    subscript(safe index: Int) -> Element? { indices.contains(index) ? self[index] : nil }
}
