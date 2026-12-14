// SPDX-License-Identifier: GPL-2.0-or-later
#include <gtk/gtk.h>
#include <poppler.h>

static void draw_page(GtkPrintOperation *operation, GtkPrintContext *context,
                      gint index, gpointer data)
{
    PopplerPage *page = poppler_document_get_page(POPPLER_DOCUMENT(data), index);
    if (!page) {
        gtk_print_operation_cancel(operation);
        return;
    }

    cairo_t *cr = gtk_print_context_get_cairo_context(context);
    double width, height;
    poppler_page_get_size(page, &width, &height);
    double available_width = gtk_print_context_get_width(context);
    double available_height = gtk_print_context_get_height(context);
    double scale = MIN(available_width / width, available_height / height);

    cairo_save(cr);
    cairo_translate(cr, (available_width - scale * width) / 2,
                        (available_height - scale * height) / 2);
    cairo_scale(cr, scale, scale);
    poppler_page_render_for_printing(page, cr);
    cairo_restore(cr);
    g_object_unref(page);
}

int main(int argc, char **argv)
{
    if (argc != 3 || !gtk_init_check(NULL, NULL))
        return 1;

    GError *error = NULL;
    GFile *file = g_file_new_for_path(argv[1]);
    PopplerDocument *document = poppler_document_new_from_gfile(file, NULL, NULL, &error);
    g_object_unref(file);
    if (!document) {
        g_printerr("%s\n", error->message);
        g_error_free(error);
        return 1;
    }

    GtkPrintOperation *operation = gtk_print_operation_new();
    GtkPageSetup *setup = gtk_page_setup_new();
    GtkPaperSize *paper = gtk_paper_size_new(GTK_PAPER_NAME_A4);
    gtk_page_setup_set_paper_size_and_default_margins(setup, paper);
    gtk_print_operation_set_default_page_setup(operation, setup);
    gtk_paper_size_free(paper);
    g_object_unref(setup);

    GtkPrintSettings *settings = gtk_print_settings_new();
    gtk_print_settings_set_use_color(settings, TRUE);
    gtk_print_operation_set_print_settings(operation, settings);
    g_object_unref(settings);
    gtk_print_operation_set_unit(operation, GTK_UNIT_POINTS);
    // The chapter PDF already includes the selected book margins.
    gtk_print_operation_set_use_full_page(operation, TRUE);
    gtk_print_operation_set_embed_page_setup(operation, TRUE);
    gtk_print_operation_set_job_name(operation, argv[2]);
    gtk_print_operation_set_n_pages(operation, poppler_document_get_n_pages(document));
    g_signal_connect(operation, "draw-page", G_CALLBACK(draw_page), document);

    GtkPrintOperationResult result = gtk_print_operation_run(
        operation, GTK_PRINT_OPERATION_ACTION_PRINT_DIALOG, NULL, &error);
    g_object_unref(operation);
    g_object_unref(document);

    if (error) {
        g_printerr("%s\n", error->message);
        g_error_free(error);
    }
    if (result == GTK_PRINT_OPERATION_RESULT_CANCEL) {
        g_print("cancelled\n");
        return 0;
    }
    return result == GTK_PRINT_OPERATION_RESULT_APPLY ? 0 : 1;
}
