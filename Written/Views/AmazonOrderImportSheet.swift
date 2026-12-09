import SwiftUI
import UIKit

/// Presents the sign-in browser as the sheet's content after the source picker closes.
@MainActor
struct AmazonOrderImportSheet: View {
    @ObservedObject var viewModel: DistillViewModel
    @Environment(\.dismiss) private var dismiss
    @State private var browserContainer = UIView()
    @State private var started = false

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Amazon")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button(viewModel.amazonStatus.isRunning ? "Cancel" : "Done") { dismiss() }
                    }
                }
        }
        .task {
            guard !started else { return }
            started = true
            viewModel.distillAmazonOrders(in: browserContainer)
        }
    }

    @ViewBuilder
    private var content: some View {
        if !started || viewModel.amazonStatus.isRunning {
            ZStack {
                ProgressView()
                BrowserContainer(view: browserContainer)
            }
        } else {
            Form {
                switch viewModel.amazonStatus {
                case .idle, .running:
                    EmptyView()
                case .done(let count):
                    Text("Amazon order history saved.")
                    Text("\(count) products")
                case .partial(let count, let missing):
                    if missing.contains("older order history") {
                        Text("Amazon only showed the current order range.")
                    }
                    if missing.contains("cloud archive upload") {
                        Text("Amazon order history is queued for upload.")
                    } else {
                        Text("Available Amazon order history saved.")
                    }
                    Text("\(count) products")
                case .failed(let message):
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
