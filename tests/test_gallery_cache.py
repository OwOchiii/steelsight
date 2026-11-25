"""Bản sao gallery trên đĩa: mở app khi mất mạng vẫn có gallery, nhận diện như lúc online."""
import numpy as np

from steelsight.people.identity import ErpGallery, GalleryCache


def _vec(seed):
    v = np.random.default_rng(seed).normal(size=512)
    return list(v / np.linalg.norm(v))


ROWS = [(5, "An02", "Nguyễn Vũ An", _vec(1)), (5, "An02", "Nguyễn Vũ An", _vec(2)),
        (6, "Duc12", None, _vec(3))]


def test_offline_start_matches_like_online(engine):
    GalleryCache(engine).save(ROWS, "buffalo_l", at=1000.0)

    rows, at = GalleryCache(engine).load("buffalo_l")       # "khởi động lại" không có mạng
    g = ErpGallery()
    g.set_rows(rows, source="cache", loaded_at=at)

    assert at == 1000.0 and g.source == "cache" and g.worker_count == 2
    assert g.name_of("5") == "Nguyễn Vũ An" and g.name_of("6") == "Duc12"
    wid, _, score = g.match(_vec(2))                       # góc thứ hai của người 5 cũng còn
    assert wid == "5" and score > 0.99


def test_each_sync_replaces_the_copy_so_erased_workers_disappear(engine):
    cache = GalleryCache(engine)
    cache.save(ROWS, "buffalo_l")
    cache.save([(6, "Duc12", None, _vec(3))], "buffalo_l")  # người 5 bị xoá trên ERP
    rows, _ = cache.load("buffalo_l")
    assert {r[0] for r in rows} == {6}
    cache.save([], "buffalo_l")                             # ERP không còn ai
    assert cache.load("buffalo_l") == ([], None)


def test_vectors_from_another_model_are_not_loaded(engine):
    GalleryCache(engine).save(ROWS, "buffalo_l")
    assert GalleryCache(engine).load("antelopev2") == ([], None)
