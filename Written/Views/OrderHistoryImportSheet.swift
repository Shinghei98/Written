import SwiftUI
import UIKit

/// Presents the sign-in browser as the sheet's content after the source picker closes.
@MainActor
struct OrderHistoryImportSheet: View {
    let source: OrderHistorySource
    @ObservedObject var viewModel: DistillViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var browserContainer = UIView()
    @State private var started = false

    var body: some View {
        NavigationStack {
            content
                .navigationTitle(source.name)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button(viewModel.status(for: source.rawValue).isRunning ? "Cancel" : "Done") { dismiss() }
                    }
                }
        }
        .task {
            guard !started else { return }
            started = true
            viewModel.distillAccountOrders(source: source, in: browserContainer)
        }
    }

    @ViewBuilder
    private var content: some View {
        if !started || viewModel.status(for: source.rawValue).isRunning {
            ZStack {
                ProgressView()
                BrowserContainer(view: browserContainer)
            }
        } else {
            Form {
                if case .failed(let message) = viewModel.status(for: source.rawValue) {
                    Text(message)
                }
            }
        }
    }

    private struct BrowserContainer: UIViewRepresentable {
        let view: UIView

        func makeUIView(context: Context) -> UIView { view }
        func updateUIView(_ uiView: UIView, context: Context) {}
    }
}
