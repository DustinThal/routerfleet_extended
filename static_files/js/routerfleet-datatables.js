/*
 * Sorting helpers for the DataTables the application ships.
 *
 * By default DataTables compares the text of a cell, so 192.168.1.100 ends up
 * before 192.168.1.2 and "2026-12-05 09:00:00" is compared character by
 * character. These types are prepended to the built-in detection, so any
 * column whose text looks like an IPv4 address or an ISO-like date is sorted
 * by value. Cells that contain links are read by their text.
 */
(function ($) {
    'use strict';

    if (!$ || !$.fn || !$.fn.dataTable || !$.fn.dataTable.ext) {
        return;
    }

    function cellText(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/<[^>]*>/g, '')
            .replace(/&nbsp;/g, ' ')
            .trim();
    }

    function looksLikeIpv4(text) {
        var parts = text.split('.');
        if (parts.length !== 4) {
            return false;
        }
        for (var i = 0; i < parts.length; i++) {
            if (!/^\d{1,3}$/.test(parts[i])) {
                return false;
            }
            if (parseInt(parts[i], 10) > 255) {
                return false;
            }
        }
        return true;
    }

    function ipv4ToNumber(text) {
        var parts = text.split('.');
        if (parts.length !== 4) {
            return 0;
        }
        var value = 0;
        for (var i = 0; i < parts.length; i++) {
            var part = parseInt(parts[i], 10);
            if (isNaN(part) || part < 0 || part > 255) {
                return 0;
            }
            value = (value * 256) + part;
        }
        return value;
    }

    function looksLikeDatetime(text) {
        return /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}$/.test(text);
    }

    function datetimeToNumber(text) {
        var match = text.match(
            /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})$/);
        if (!match) {
            return 0;
        }
        return Date.UTC(
            parseInt(match[1], 10),
            parseInt(match[2], 10) - 1,
            parseInt(match[3], 10),
            parseInt(match[4], 10),
            parseInt(match[5], 10),
            parseInt(match[6], 10)
        );
    }

    $.fn.dataTable.ext.type.detect.unshift(function (data) {
        var text = cellText(data);
        if (looksLikeIpv4(text)) {
            return 'ip-address';
        }
        if (looksLikeDatetime(text)) {
            return 'datetime';
        }
        return null;
    });

    $.fn.dataTable.ext.type.order['ip-address-pre'] = function (data) {
        return ipv4ToNumber(cellText(data));
    };

    $.fn.dataTable.ext.type.order['datetime-pre'] = function (data) {
        return datetimeToNumber(cellText(data));
    };
})(jQuery);
