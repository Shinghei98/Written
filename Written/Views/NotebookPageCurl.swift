#if WRITTEN_INTERNAL_RECALL
import SwiftUI
import UIKit

/// UIKit owns the forward curl, including cancellation. After it settles,
/// the notebook displays the sticker sheet with its own swipe-to-return.
struct NotebookPageCurl<Sheet: View>: UIViewControllerRepresentable {
    @Binding var turning: Bool
    let first: Sheet
    let second: Sheet
    let onOpen: () -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    func makeUIViewController(context: Context) -> UIPageViewController {
        let pager = UIPageViewController(transitionStyle: .pageCurl, navigationOrientation: .horizontal,
                                         options: [.spineLocation: UIPageViewController.SpineLocation.min.rawValue])
        let coordinator = context.coordinator
        pager.dataSource = coordinator
        pager.delegate = coordinator
        pager.view.backgroundColor = .clear
        pager.setViewControllers([coordinator.first], direction: .forward, animated: false)
        return pager
    }

    func updateUIViewController(_ pager: UIPageViewController, context: Context) {
        let coordinator = context.coordinator
        coordinator.onOpen = onOpen
        guard !turning else { return }
        coordinator.first.rootView = first
        coordinator.second.rootView = second
    }

    @MainActor
    final class Coordinator: NSObject, UIPageViewControllerDataSource, UIPageViewControllerDelegate {
        let first: UIHostingController<Sheet>
        let second: UIHostingController<Sheet>
        var onOpen: () -> Void
        @Binding var turning: Bool

        init(_ notebook: NotebookPageCurl) {
            first = UIHostingController(rootView: notebook.first)
            second = UIHostingController(rootView: notebook.second)
            onOpen = notebook.onOpen
            _turning = notebook.$turning
            super.init()
            for sheet in [first, second] {
                if #available(iOS 16.4, *) { sheet.safeAreaRegions = [] }
                sheet.view.backgroundColor = .white
            }
        }

        func pageViewController(_ pager: UIPageViewController,
                                viewControllerBefore page: UIViewController) -> UIViewController? {
            nil
        }

        func pageViewController(_ pager: UIPageViewController,
                                viewControllerAfter page: UIViewController) -> UIViewController? {
            page === first ? second : nil
        }

        func pageViewController(_ pager: UIPageViewController, willTransitionTo pending: [UIViewController]) {
            turning = true
        }

        func pageViewController(_ pager: UIPageViewController, didFinishAnimating finished: Bool,
                                previousViewControllers: [UIViewController], transitionCompleted completed: Bool) {
            turning = false
            if completed, pager.viewControllers?.first === second { onOpen() }
        }
    }
}
#endif
